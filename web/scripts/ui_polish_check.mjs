// Focused behavioral regressions. Only run on an explicitly isolated LOCAL server: this resets its demo data.
// node web/scripts/ui_polish_check.mjs http://127.0.0.1:8030 --isolated
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const base = process.argv[2]
if (!base || !['127.0.0.1', 'localhost'].includes(new URL(base).hostname) || !process.argv.includes('--isolated') || new URL(base).port === '8001') {
  throw new Error('Requires a private local server and --isolated; never use the rehearsal or public service.')
}
const browser = await chromium.launch({ channel: 'chrome', headless: true })
let failed = 0
let total = 0
async function test(name, fn) {
  total++
  await fetch(base + '/api/demo', { method: 'DELETE' })
  const ctx = await browser.newContext({ viewport: { width: 1366, height: 768 }, reducedMotion: 'reduce' })
  const page = await ctx.newPage()
  page.setDefaultTimeout(6000)
  await page.addInitScript(() => { if (!localStorage.getItem('ff.asof')) localStorage.setItem('ff.asof', '2026-09-15') })
  try { await fn(page, ctx); console.log('PASS ' + name) }
  catch (e) { failed++; console.log('FAIL ' + name + ': ' + e.message) }
  finally { await ctx.close() }
}
const draft = async (p) => {
  await p.goto(base + '/investigate/4?focus=act', { waitUntil: 'networkidle' })
  await p.getByLabel('Action 1', { exact: true }).waitFor()
}

await test('rapid checklist edits persist after slow save and reload', async (p) => {
  await p.goto(base + '/plans/plan-lanford-med-surg-night', { waitUntil: 'networkidle' })
  await p.route('**/api/plans/*/actions/*', async route => {
    await new Promise(resolve => setTimeout(resolve, 600))
    await route.continue()
  })
  await p.getByLabel('Task 1', { exact: true }).fill('Restore the restock and verify the log with the charge nurse.')
  await p.getByLabel('Task 1 responsible').fill('Priya Singh — verify the log')
  await p.getByRole('heading', { name: 'Checklist', exact: true }).click()
  await p.waitForTimeout(1700)
  await p.reload({ waitUntil: 'networkidle' })
  assert.equal(await p.getByLabel('Task 1 responsible').inputValue(), 'Priya Singh — verify the log')
  assert.equal(await p.getByLabel('Task 1', { exact: true }).inputValue(), 'Restore the restock and verify the log with the charge nurse.')
})

await test('regeneration requires a deliberate replacement of edited tasks', async p => {
  await draft(p)
  const custom = 'Keep the charge nurse check-in in my edited task.'
  await p.getByLabel('Action 1', { exact: true }).fill(custom)
  await p.getByRole('button', { name: 'Edit and regenerate', exact: true }).click()
  assert.equal(await p.getByLabel('Action 1', { exact: true }).inputValue(), custom)
  await p.getByRole('button', { name: 'Keep my tasks', exact: true }).click()
  assert.equal(await p.getByLabel('Action 1', { exact: true }).inputValue(), custom)
})

await test('invalid draft identifies the task field and keeps other edits', async p => {
  await draft(p)
  await p.getByLabel('Plan owner', { exact: true }).fill('Priya Singh — retained owner')
  await p.getByLabel('Action 1', { exact: true }).fill('x')
  await p.getByRole('button', { name: 'Approve plan', exact: true }).click()
  await p.getByText('Use at least 3 characters for this task.', { exact: true }).waitFor()
  assert.equal(await p.getByLabel('Plan owner', { exact: true }).inputValue(), 'Priya Singh — retained owner')
  assert.equal((await (await fetch(base + '/api/plans')).json()).filter(x => x.request_id).length, 0)
})

await test('changing Ask context clears the previous unit answer', async p => {
  await p.goto(base + '/ask', { waitUntil: 'networkidle' })
  const panel = p.getByRole('region', { name: 'AI-assisted investigation' })
  await panel.getByRole('button', { name: 'Why flagged?', exact: true }).click()
  await panel.getByRole('article').first().waitFor()
  await panel.getByLabel('Context: team').selectOption('1')
  assert.equal(await panel.getByRole('article').count(), 0, 'Old answer remained under the new unit heading')
})

await test('report from existing investigation uses the current demo date', async p => {
  await draft(p)
  await p.getByRole('button', { name: 'Approve plan', exact: true }).click()
  await p.waitForURL('**/plans/*')
  await p.goto(base + '/investigate/4?focus=act', { waitUntil: 'networkidle' })
  const report = p.getByRole('link').filter({ has: p.getByRole('button', { name: 'Plan report' }) })
  assert.match(await report.getAttribute('href'), /as_of=2026-09-15/)
})

await test('reset returns to the initial clock and clears rehearsal drafts', async p => {
  await draft(p)
  await p.getByLabel('Plan owner', { exact: true }).fill('Old rehearsal edit')
  await p.getByRole('button', { name: /Demo clock:/ }).click()
  await p.getByRole('button', { name: /Nov 30, 2026/ }).click()
  await p.getByRole('button', { name: /User menu:/ }).click()
  await p.getByRole('button', { name: /Reset demo/ }).click()
  await p.waitForURL(base + '/')
  await p.getByText('Med-Surg Night needs attention', { exact: true }).waitFor()
  assert.equal(await p.evaluate(() => localStorage.getItem('ff.asof')), '2026-09-15')
  assert.equal(await p.evaluate(() => Object.keys(localStorage).filter(k => k.startsWith('ff.draft.')).length), 0)
})

await test('citation closes with Escape and returns keyboard focus', async p => {
  await p.goto(base + '/investigate/4', { waitUntil: 'networkidle' })
  const citation = p.getByRole('button', { name: 'Evidence Y1', exact: true }).first()
  await citation.click()
  await p.keyboard.press('Escape')
  assert.equal(await citation.getAttribute('aria-expanded'), 'false')
  assert.equal(await citation.evaluate(e => e === document.activeElement), true)
})

await test('approval pending, lost response and retry record one approved plan', async p => {
  await draft(p)
  await p.getByLabel('Plan owner', { exact: true }).fill('Hana Mensah — night unit lead')
  let attempts = 0
  await p.route('**/api/plans', async route => {
    if (route.request().method() !== 'POST') return route.continue()
    attempts++
    if (attempts === 1) {
      await new Promise(r => setTimeout(r, 800))
      await route.fetch() // server accepts, but the browser loses the reply
      await route.abort('failed')
    } else await route.continue()
  })
  await p.getByRole('button', { name: 'Approve plan', exact: true }).click()
  assert.equal(await p.getByRole('button', { name: 'Saving…', exact: true }).isDisabled(), true)
  await p.getByRole('alert').filter({ hasText: 'Not saved' }).waitFor()
  assert.equal(await p.getByLabel('Plan owner', { exact: true }).inputValue(), 'Hana Mensah — night unit lead')
  await p.getByRole('button', { name: 'Approve plan', exact: true }).dblclick()
  await p.waitForURL('**/plans/*')
  const saved = (await (await fetch(base + '/api/plans')).json()).filter(x => x.request_id)
  assert.equal(saved.length, 1)
  assert.equal(saved[0].status, 'approved')
  assert.equal(saved[0].owner, 'Hana Mensah — night unit lead')
  assert.equal(attempts, 2, 'Only the deliberate retry should send a second request')
})

await test('failed checklist save retains edits and retry persists them', async p => {
  await p.goto(base + '/plans/plan-lanford-med-surg-night', { waitUntil: 'networkidle' })
  await p.route('**/api/plans/*/actions/*', route => route.fulfill({ status: 503, contentType: 'application/json', body: '{"detail":"Temporary test failure"}' }), { times: 1 })
  await p.getByLabel('Task 1 responsible').fill('Priya Singh — retained after failure')
  await p.getByRole('heading', { name: 'Checklist', exact: true }).click()
  await p.getByRole('button', { name: 'Retry save' }).click()
  await p.getByRole('status').filter({ hasText: 'Saved' }).waitFor()
  await p.reload({ waitUntil: 'networkidle' })
  assert.equal(await p.getByLabel('Task 1 responsible').inputValue(), 'Priya Singh — retained after failure')
})

await test('failed regeneration preserves the edited draft', async p => {
  await draft(p)
  await p.getByLabel('Action 1', { exact: true }).fill('Retain this task after a service failure.')
  await p.route('**/api/plans/regenerate', route => route.fulfill({ status: 503, contentType: 'application/json', body: '{"detail":"Temporary test failure"}' }))
  await p.getByRole('button', { name: 'Edit and regenerate', exact: true }).click()
  await p.getByRole('button', { name: 'Replace tasks and regenerate' }).click()
  await p.getByRole('alert').filter({ hasText: 'Could not regenerate' }).waitFor()
  assert.equal(await p.getByLabel('Action 1', { exact: true }).inputValue(), 'Retain this task after a service failure.')
  assert.equal(await p.getByRole('button', { name: 'Approve plan', exact: true }).isEnabled(), true)
})

await test('question failure retains input, delayed retry locks context and recovers', async p => {
  await p.goto(base + '/ask', { waitUntil: 'networkidle' })
  const panel = p.getByRole('region', { name: 'AI-assisted investigation' })
  let attempts = 0
  await p.route('**/api/investigate', async route => {
    if (++attempts === 1) return route.fulfill({ status: 503, contentType: 'application/json', body: '{"detail":"Temporary test failure"}' })
    await new Promise(r => setTimeout(r, 900)); await route.continue()
  })
  await panel.getByLabel('Ask a question').fill('Why flagged?')
  await panel.getByRole('button', { name: 'Ask', exact: true }).click()
  await panel.getByRole('alert').waitFor()
  assert.equal(await panel.getByLabel('Ask a question').inputValue(), 'Why flagged?')
  await panel.getByRole('button', { name: 'Try again' }).click()
  assert.equal(await panel.getByLabel('Context: team').isDisabled(), true)
  await panel.getByRole('article').waitFor()
  assert.equal(await panel.getByLabel('Context: team').isEnabled(), true)
  assert.match(await panel.innerText(), /rules|Prepared/i)
})

await test('unknown plan and unavailable API expose recovery actions', async p => {
  await p.goto(base + '/plans/not-a-plan', { waitUntil: 'networkidle' })
  await p.getByRole('button', { name: 'Back to action plans' }).click()
  await p.waitForURL(base + '/plans')
  await p.route('**/api/board*', route => route.fulfill({ status: 503, contentType: 'application/json', body: '{"detail":"Temporary test failure"}' }))
  await p.goto(base + '/', { waitUntil: 'networkidle' })
  await p.getByRole('alert').filter({ hasText: 'Temporary test failure' }).waitFor()
  await p.unroute('**/api/board*')
  await p.getByRole('button', { name: 'Try again', exact: true }).click()
  await p.getByText('Med-Surg Night needs attention', { exact: true }).waitFor()
})

await test('narrow follow-up keeps conversation and context', async p => {
  await p.setViewportSize({ width: 390, height: 844 })
  await p.goto(base + '/investigate/4', { waitUntil: 'networkidle' })
  await p.getByRole('button', { name: 'Ask about this unit', exact: true }).click()
  const panel = p.getByRole('region', { name: 'AI-assisted investigation' })
  let first
  for (const question of ['Why is Med-Surg Night flagged?', 'Could staffing explain this?']) {
    const before = await panel.getByRole('article').count()
    await panel.getByLabel('Ask a question').fill(question)
    const posted = p.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/api/investigate'))
    await panel.getByRole('button', { name: 'Ask', exact: true }).click()
    const response = await posted
    let answer = await response.json()
    await panel.getByRole('article').nth(before).waitFor()
    answer = await (await fetch(base + '/api/investigate/' + answer.id)).json()
    if (first) {
      assert.equal(response.request().postDataJSON().conversation_id, first.conversation_id)
      assert.equal(answer.conversation_id, first.conversation_id)
      assert.equal(answer.context.team_id, 4)
    } else first = answer
  }
})

await test('unavailable external benchmark is visible and unknown explanation is clarified', async p => {
  await p.goto(base + '/ask', { waitUntil: 'networkidle' })
  const panel = p.getByRole('region', { name: 'AI-assisted investigation' })
  for (const question of ['What is the external Gallup benchmark?', 'Could pay explain this?']) {
    const n = await panel.getByRole('article').count()
    await panel.getByLabel('Ask a question').fill(question)
    await panel.getByRole('button', { name: 'Ask', exact: true }).click()
    const answer = panel.getByRole('article').nth(n)
    await answer.waitFor()
    if (n === 0) {
      await answer.getByText('External benchmark', { exact: true }).waitFor()
      await answer.getByText('Unavailable. The data this needs is not in this prototype.', { exact: true }).waitFor()
    } else {
      assert.match(await answer.innerText(), /cannot identify a supported check/)
      assert.doesNotMatch(await answer.innerText(), /Staffing shortage:/)
    }
  }
})

await browser.close()
console.log(`\n${total - failed} passed, ${failed} failed`)
process.exitCode = failed ? 1 : 0
