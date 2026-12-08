import { api, type Quality as QualityData } from '../../lib/api'
import { useLoad } from '../../lib/store'
import { Badge, Card, CardHeader, CsvButton, PageHeader, PageSkeleton } from '../../components/ui'

/* v0.11 pass 1 (Nov 3, 2026): Settings > Quality. The measured quality of the AI-assisted parts, read from saved
 * result files: pass rates per test pack, declines, grounding, latency, usefulness, and the gold-question matrices.
 * Moved from the Trust & method page; the method essay went to the deck and docs/ARCHITECTURE.md. */

const d = (ts?: string) => (ts ? new Date(ts).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }) : '—')
const pct = (a: number, b: number) => (b ? `${Math.round((a / b) * 100)}%` : '—')

function Src({ file, ts }: { file: string; ts?: string }) {
  return <span className="font-mono text-[11px] text-fg-faint break-all">{file}{ts ? ` · ${d(ts)}` : ''}</span>
}

function QualityTab({ q }: { q: QualityData }) {
  return (
    <div className="space-y-6">
      <Card pad={false}>
        <div className="p-5 pb-0"><CardHeader title="Pass rate by test pack" sub="First recorded run vs the latest run. Every number is read from the saved result file shown under it."
          right={<CsvButton filename="quality_packs.csv" rows={() => q.packs.map((p) => ({ pack: p.pack, note: p.note, mode: p.mode ?? '', first_passed: p.first?.passed ?? '', first_total: p.first?.total ?? '', first_file: p.first?.file ?? '', now_passed: p.now?.passed ?? '', now_total: p.now?.total ?? '', now_file: p.now?.file ?? '' }))} />} /></div>
        <div className="overflow-x-auto scroll-thin">
          <table className="w-full min-w-[720px] text-[13.5px]">
            <thead><tr className="border-y border-border bg-canvas/60 text-left text-[12px] text-fg-mute"><th className="px-5 py-2.5 font-medium">Pack</th><th className="px-3 py-2.5 font-medium">Mode</th><th className="px-3 py-2.5 font-medium">First run</th><th className="px-3 py-2.5 font-medium">Now</th></tr></thead>
            <tbody>{q.packs.map((p, i) => (
              <tr key={i} className="border-b border-border last:border-0 align-top">
                <td className="px-5 py-3"><div className="font-medium">{p.pack}</div><div className="text-[12px] text-fg-mute">{p.note}</div></td>
                <td className="px-3 py-3">{p.mode ?? '—'}</td>
                <td className="px-3 py-3">{p.first ? <><div className="tnum font-medium">{p.first.passed}/{p.first.total} <span className="text-fg-mute font-normal">({pct(p.first.passed, p.first.total)})</span></div><Src file={p.first.file} ts={p.first.ts} /></> : <Badge tone="neutral">pending</Badge>}</td>
                <td className="px-3 py-3">{p.now ? <><div className="tnum font-semibold">{p.now.passed}/{p.now.total} <span className="text-fg-mute font-normal">({pct(p.now.passed, p.now.total)})</span></div><Src file={p.now.file} ts={p.now.ts} /></> : <Badge tone="neutral">pending</Badge>}</td>
              </tr>))}</tbody>
          </table>
        </div>
      </Card>
      <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
        <Card>
          <CardHeader title="Declines when it should" sub="Cases that must refuse, suppress or say 'insufficient' (rules mode)" />
          {q.declines.map((x) => <div key={x.file} className="flex items-baseline justify-between border-t border-border py-2.5 first:border-0"><Src file={x.file} ts={x.ts} /><span className="tnum font-semibold">{x.correct}/{x.total}</span></div>)}
        </Card>
        <Card>
          <CardHeader title="Numbers checked against the evidence" sub="Every number in a model-written brief must appear in the SQL results or evidence" />
          {q.grounding ? <><div className="text-[26px] font-semibold tnum">{q.grounding.checked} of {q.grounding.total}</div><p className="text-[12.5px] text-fg-mute">across {q.grounding.briefs} model-written briefs (the prepared answers)</p><Src file={q.grounding.file} ts={q.grounding.generated[0]} /></> : <p className="text-fg-mute">No model-written briefs saved yet.</p>}
        </Card>
        <Card>
          <CardHeader title="Time per question" sub="From the latest saved runs (gold + adversarial)" />
          {q.latency.map((l) => (
            <div key={l.mode} className="border-t border-border py-2.5 first:border-0">
              <div className="flex items-baseline justify-between"><span className="font-medium">{l.mode}</span><span className="tnum">p50 {l.p50 ?? '—'} s · p95 {l.p95 ?? '—'} s <span className="text-fg-mute">(n={l.n})</span></span></div>
              <div className="mt-0.5">{l.files.map((f) => <div key={f}><Src file={f} /></div>)}</div>
            </div>))}
        </Card>
        <Card>
          <CardHeader title="Was it useful?" sub="Yes / no from users on Ask briefs and plans" />
          {q.feedback.total === 0 ? <p className="text-[13.5px] text-fg-mute">No data yet. Counts appear here as people answer "Useful?" in the app.</p> : (
            <><div className="text-[26px] font-semibold tnum">{q.feedback.useful} of {q.feedback.total} useful</div>
              <ul className="mt-2 text-[12.5px] text-fg-soft">{Object.entries(q.feedback.reasons).map(([k, v]) => <li key={k}>{k}: {v}</li>)}</ul></>)}
          <Src file={q.feedback.file} />
        </Card>
      </div>
      <p className="text-[12px] text-fg-mute">The gold and adversarial packs were written by the builder, so they are not independent. The holdout pack is for a teammate who has not seen the planted answers.</p>
      <p className="text-[12px] text-fg-mute">Approvals are recorded as decisions. An approval is never evidence that an answer was correct; correctness is measured by the packs above and, at the review date, by the operating number.</p>
    </div>
  )
}

export default function Quality() {
  const q = useLoad(() => api.quality(), [])
  const ev = useLoad(() => api.evals(), [])
  return (
    <div>
      <PageHeader title="Quality" sub="How we know the answers are right: every number below is read from a saved result file, never typed." />
      {!q.data ? <PageSkeleton /> : <QualityTab q={q.data} />}
      <h3 className="mt-8 mb-3 text-[15px] font-semibold">Gold questions</h3>
      {!ev.data ? <PageSkeleton /> : (
          <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
            {ev.data.map((e) => (
              <Card key={e.file}>
                <CardHeader title={e.model === 'rules-only' ? 'Rules mode (no model)' : e.model} sub={`Gold questions scored against planted answers · ${e.ts?.slice(0, 10)}`} right={<span className="text-[26px] font-semibold tnum">{e.passed}/{e.total}</span>} />
                <div className="grid grid-cols-4 gap-2 text-center text-[12px]">
                  {Object.entries(e.matrix ?? {}).filter(([k]) => k !== 'FN*').map(([k, n]) => <div key={k} className="rounded-lg bg-canvas py-2.5"><div className="text-[18px] font-semibold tnum">{n}</div><div className="text-fg-mute">{k}</div></div>)}
                </div>
                <p className="mt-3 text-[12px] text-fg-mute">Refusals and suppressions count as true negatives.</p>
              </Card>
            ))}
            <Card className="md:col-span-2 border-warn-100 bg-warn-50/50"><p className="text-[13px] text-warn-700"><b>Known limit.</b> The team wrote both the data and the gold questions. A held-out set written by someone who has not seen the planted answers, and a small user test with nurse managers, are next.</p></Card>
          </div>
      )}
    </div>
  )
}
