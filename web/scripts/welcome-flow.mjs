// End-to-end account rehearsal. The Python fixture owns a local GoTrue instance and mail catcher.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { chromium, webkit } from 'playwright-core'

const {origin, email, password, visitor, mail} = JSON.parse(readFileSync(0,'utf8'))
assert.equal(origin,'http://localhost:5173')
assert.equal(mail,'http://127.0.0.1:55324')
const browser = process.env.FF_TEST_BROWSER === 'webkit'
  ? await webkit.launch({headless:true})
  : await chromium.launch({channel:'chrome',headless:true})
const guest = await browser.newContext({viewport:{width:390,height:844}})
const owner = await browser.newContext()
const contact = await guest.newPage()
const admin = await owner.newPage()
const reports = []
for (const context of [guest, owner]) context.on('page',page=>page.on('pageerror',e=>reports.push(e.name)))
contact.on('pageerror',e=>reports.push(e.name))
admin.on('pageerror',e=>reports.push(e.name))

const axeScript = readFileSync(createRequire(import.meta.url).resolve('axe-core/axe.min.js'),'utf8')
async function audit(page, label) {
  await page.addScriptTag({content:axeScript})
  const issues = await page.evaluate(async () => {
    const result = await window.axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21a','wcag21aa']}})
    return result.violations.map(v=>({id:v.id, selectors:v.nodes.map(n=>n.target)}))
  })
  assert.deepEqual(issues,[], label+' accessibility violations: '+JSON.stringify(issues))
}

async function signIn(page, address, secret) {
  await page.getByLabel('Email or username',{exact:true}).fill(address)
  await page.getByLabel('Password',{exact:true}).fill(secret)
  await page.getByRole('button',{name:'Sign in',exact:true}).click()
}
async function signOut(page) {
  await page.getByRole('button',{name:'Account menu'}).click()
  await page.getByRole('button',{name:'Sign out'}).click()
  await page.getByRole('link',{name:'Sign in',exact:true}).waitFor()
}
async function mailRecoveryLink() {
  for (let attempt=0;attempt<25;attempt++) {
    const result=await fetch(mail+'/api/v1/search?query='+encodeURIComponent('to:'+visitor))
    assert.equal(result.status,200)
    const list=await result.json()
    const message=list.messages?.find(row=>row.To?.some(to=>to.Address===visitor))
    if(message) {
      const data=await (await fetch(mail+'/api/v1/message/'+message.ID)).json()
      const html=data.HTML || ''
      const match=html.match(/href="([^"]+)"/i)
      assert.ok(match, 'Recovery email contains a link')
      const link=new URL(match[1].replaceAll('&amp;','&'))
      assert.equal(link.origin,'http://127.0.0.1:55321')
      return link.href
    }
    await new Promise(resolve=>setTimeout(resolve,200))
  }
  throw Error('Local recovery message did not arrive')
}
try {
  await contact.goto(origin+'/')
  await contact.getByRole('heading',{name:'Turn Workforce Insights Into Action'}).waitFor()
  assert.equal(await contact.evaluate(()=>document.documentElement.scrollWidth),390)
  await audit(contact,'Mobile welcome')
  for (const [kind,label] of [['demo','Request a demo'],['invitation','Request an invitation']]) {
    await contact.getByRole('link',{name:label,exact:true}).click()
    await audit(contact,label)
    await contact.getByLabel('Your name').fill('Test requester')
    await contact.getByLabel('Organization').fill('Test hospital')
    await contact.getByLabel('Email address').fill(visitor)
    if(kind==='demo') {
      await contact.route('**/api/access-requests',route=>route.fulfill({status:503,body:'{}'}),{times:1})
      await contact.getByRole('button',{name:label}).click()
      await contact.getByRole('alert').waitFor()
      assert.equal(await contact.getByLabel('Email address').inputValue(),visitor)
    }
    await contact.getByRole('button',{name:label}).click()
    await contact.getByRole('heading',{name:'Request received.'}).waitFor()
    await audit(contact,'Request receipt')
    await contact.getByRole('link',{name:'Return to home'}).click()
  }
  console.log('Mobile intake, error retry, demo and invitation receipts passed.')
  await admin.goto(origin+'/settings/members')
  await admin.getByLabel('Email',{exact:true}).waitFor()
  await audit(admin,'Sign in')
  await signIn(admin,email,password)
  const invitation=admin.getByRole('listitem').filter({hasText:'Invitation · Test requester'})
  const demo=admin.getByRole('listitem').filter({hasText:'Demo · Test requester'})
  await demo.getByRole('button',{name:'Mark reviewed'}).click()
  await demo.waitFor({state:'hidden'})
  await audit(admin,'Request inbox and workspace members')
  await invitation.getByRole('button',{name:'Prepare invitation'}).click()
  assert.equal(await admin.getByLabel('Email',{exact:true}).inputValue(),visitor)
  await admin.getByLabel('Role',{exact:true}).selectOption('manager')
  await admin.getByLabel('Assigned teams').selectOption('4')
  await admin.getByRole('button',{name:'Create invitation link'}).click()
  const linkField=admin.getByLabel('Share this sign-in link privately',{exact:false})
  const original=await linkField.inputValue()
  const pending=admin.getByRole('listitem').filter({has:admin.getByRole('button',{name:'Renew invitation'})})
  await pending.getByRole('button',{name:'Renew invitation'}).click()
  await admin.waitForFunction(initial=>Array.from(document.querySelectorAll('input[readonly]')).some(el=>el.value && el.value!==initial),original)
  const link=await linkField.inputValue()
  assert.equal(new URL(link).origin,'http://127.0.0.1:55321')
  await invitation.getByRole('button',{name:'Mark reviewed'}).click()
  await admin.getByLabel('Show',{exact:true}).selectOption('reviewed')
  await demo.waitFor();await invitation.waitFor()
  console.log('Admin inbox, both request types, review and manual invitation passed.')
  const initial=randomUUID(), changed=randomUUID(), recovered=randomUUID()
  await contact.goto(link)
  await contact.getByRole('heading',{name:'Set your password'}).waitFor()
  // Auth removes the original single-use fragment before the password is saved.
  await contact.reload()
  const setup=contact.getByLabel('New password (12 characters minimum)')
  await setup.waitFor({timeout:6000})
  await audit(contact,'Set first password')
  await setup.fill('1234')
  assert.equal(await setup.evaluate(el=>el.validity.tooShort),true)
  await setup.fill(initial)
  await contact.getByRole('button',{name:'Save password'}).click()
  await contact.getByRole('button',{name:'Account menu'}).click()
  await contact.getByRole('link',{name:'Account settings'}).click()
  await contact.getByLabel('Display name').waitFor()
  await audit(contact,'Account settings')
  await contact.getByLabel('Display name').fill('Rehearsal manager')
  await contact.getByRole('button',{name:'Save name'}).click()
  await contact.getByText('Display name saved.').waitFor()
  await contact.getByLabel('Current password').fill(randomUUID())
  await contact.getByLabel('New password (12 characters minimum)').fill(changed)
  await contact.getByRole('button',{name:'Update password'}).click()
  await contact.getByRole('alert').waitFor()
  await contact.getByLabel('Current password').fill(initial)
  await contact.getByLabel('New password (12 characters minimum)').fill(changed)
  await contact.getByRole('button',{name:'Update password'}).click()
  await contact.getByText('Password updated.').waitFor()
  await signOut(contact)
  await contact.getByRole('link',{name:'Sign in',exact:true}).click()
  await signIn(contact,visitor,initial)
  await contact.getByRole('alert').waitFor()
  await signIn(contact,visitor,changed)
  await contact.getByRole('button',{name:'Account menu'}).waitFor()
  await signOut(contact)
  console.log('First password, changed password, invalid password, profile, sign-in and sign-out passed.')
  await contact.getByRole('link',{name:'Sign in',exact:true}).click()
  await contact.getByLabel('Email or username',{exact:true}).fill(visitor)
  await contact.route('**/auth/v1/recover*', route => route.fulfill({
    status:403, contentType:'application/json',
    body:JSON.stringify({error_code:'email_address_not_authorized',msg:'Email address not authorized'}),
  }), {times:1})
  await contact.getByRole('button',{name:'Forgot password?'}).click()
  await contact.getByText(/This workspace cannot send a reset email/).waitFor()
  await contact.getByRole('button',{name:'Forgot password?'}).click()
  await contact.getByRole('status').waitFor()
  const reset=await mailRecoveryLink()
  await contact.goto(reset)
  await contact.getByLabel('New password (12 characters minimum)').fill(recovered)
  await contact.getByRole('button',{name:'Save password'}).click()
  await contact.getByRole('button',{name:'Account menu'}).waitFor()
  await signOut(contact)
  const replay = await fetch(reset, {redirect:'manual'})
  assert.ok([302,303].includes(replay.status))
  const denied = new URL(replay.headers.get('location'))
  assert.equal(new URLSearchParams(denied.hash.slice(1)).get('error_code'), 'otp_expired')
  // GoTrue can fall back to its site URL for an expired link. Exercise that exact
  // path and fragment on the local fixture, where the same app is running.
  const expiredTab = await guest.newPage()
  await expiredTab.goto(origin+denied.pathname+denied.search+denied.hash)
  await expiredTab.getByText(/This setup link is unavailable/).waitFor()
  await expiredTab.close()
  await contact.getByRole('link',{name:'Sign in',exact:true}).click()
  await signIn(contact,visitor,recovered)
  await contact.getByRole('button',{name:'Account menu'}).waitFor()
  console.log('Local mail delivery, password recovery, single-use link and recovered login passed.')
  await admin.reload()
  const row=admin.getByRole('listitem').filter({hasText:'Rehearsal manager'})
  await row.getByRole('button',{name:'Edit access'}).click()
  await row.getByLabel('Workspace access enabled').uncheck()
  await row.getByRole('button',{name:'Save access'}).click()
  await row.getByText(/Access disabled/).waitFor()
  await contact.reload()
  await contact.getByRole('heading',{name:'Workspace access pending'}).waitFor()
  console.log('Access removal blocked an existing session. Local rehearsal complete.')
  assert.deepEqual(reports,[])
} finally {await browser.close()}
