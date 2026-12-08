import { useState } from 'react'
import { RotateCcw } from 'lucide-react'
import { api, type Cost, type Value as ValueCase } from '../../lib/api'
import { money, num } from '../../lib/format'
import { useLoad, useStore } from '../../lib/store'
import { Badge, Button, Card, CardHeader, CsvButton, ErrorState, PageHeader, PageSkeleton, Stat } from '../../components/ui'

/* v0.11 pass 1 (Nov 3, 2026): Settings > Costs and value. The unit costs the board prices with, each sourced or labelled,
 * and the hospital-scale scenario Prof. Hall asked for on Oct 21 (Review tier 3 links here). The pricing hypothesis and
 * the vendor benchmarks left the product for the deck; /welcome shows the two tiers. */

const KIND: Record<Cost['kind'], { label: string; tone: 'brand' | 'warn' | 'neutral' }> = {
  sourced: { label: 'Sourced', tone: 'brand' }, assumption: { label: 'Assumption', tone: 'warn' },
  client_entered: { label: 'Client-entered (fictional)', tone: 'neutral' }, none: { label: 'No source', tone: 'neutral' },
}

function CostRow({ k, c, onSave }: { k: string; c: Cost; onSave: (k: string, v: number) => Promise<void> }) {
  const [v, setV] = useState(String(c.value))
  const [err, setErr] = useState<string | null>(null)
  const save = async () => {
    const n = Number(v)
    if (v.trim() === '' || !Number.isFinite(n) || n < 0) { setErr('Enter a number of 0 or more'); return }
    if (n === c.value) return
    setErr(null)
    try { await onSave(k, n) } catch (e) { setErr(String((e as Error).message)) }
  }
  return (
    <div className="grid grid-cols-1 gap-3 border-t border-border py-4 first:border-0 md:grid-cols-[1fr_150px_1.4fr] md:items-start">
      <div><div className="font-medium text-[13.5px]">{c.label}</div><div className="mt-1"><Badge tone={KIND[c.kind].tone}>{KIND[c.kind].label}</Badge></div></div>
      <div>
        <div className="flex items-center rounded-lg border border-border-strong focus-within:ring-4 focus-within:ring-brand/10">
          <span className="pl-3 text-fg-mute">$</span>
          <input inputMode="decimal" value={v} onChange={(e) => setV(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && save()} onBlur={save}
            className="w-full bg-transparent px-2 py-2 tnum font-medium focus:outline-none" aria-label={c.label} />
        </div>
        <div className="mt-1 text-[11.5px] text-fg-mute">{c.unit}</div>
        {err && <div className="mt-1 text-[12px] text-crit-700">{err}</div>}
      </div>
      <div className="text-[12.5px] leading-snug text-fg-soft">{c.source}<div className="mt-1 text-fg-mute">{c.note}</div></div>
    </div>
  )
}

export default function Costs() {
  const { meta } = useStore()
  const site = meta?.site_word ?? 'site'
  const costs = useLoad(() => api.costs(), [])
  const [tick, setTick] = useState(0)
  const [head, setHead] = useState(300)
  const value = useLoad(() => api.value(head) as Promise<ValueCase>, [tick, head])
  if (costs.error) return <ErrorState error={costs.error} />
  if (!costs.data || !value.data) return <PageSkeleton />
  const v = value.data
  // Sector rates come from the API's sourced inputs (turnover first, injury second), never typed here.
  const turnoverRate = v.inputs[0]?.value ?? 0, injuryRate = v.inputs[1]?.value ?? 0
  const save = async (k: string, n: number) => { costs.setData(await api.putCosts({ [k]: n })); setTick((t) => t + 1) }
  const reset = async () => { costs.setData(await api.resetCosts()); setTick((t) => t + 1) }
  const big = 'font-semibold tracking-[-0.02em] tnum leading-none'
  return (
    <div>
      <PageHeader title="Costs and value"
        sub={<>The unit costs every dollar figure in this workspace is built from, and what better engagement is worth to one {site} a year. Every figure shows its source or its assumption.</>}
        actions={<Button variant="secondary" icon={<RotateCcw size={15} />} onClick={reset}>Reset inputs</Button>} />

      <Card className="mb-6 ring-2 ring-brand/15">
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-[1.4fr_1fr] lg:items-center">
          <div>
            <div className="eyebrow">Worth to one {site}, per year</div>
            <div className={`mt-3 text-[40px] md:text-[48px] text-fg ${big}`}>{money(v.low)}</div>
            <div className={`mt-2 text-[26px] md:text-[30px] text-fg-soft ${big}`}><span className="text-[16px] font-normal text-fg-mute">to </span>{money(v.high)}</div>
            <p className="mt-4 max-w-xl text-[14px] leading-relaxed text-fg-soft">{v.scenario}</p>
          </div>
          <div className="rounded-xl border border-border bg-canvas/70 p-4">
            <div className="label">The assumptions, in one place</div>
            <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1.5 text-[13px]">
              <dt className="text-fg-mute">Size</dt><dd className="tnum font-medium">{num(v.headcount)} nursing and support staff</dd>
              <dt className="text-fg-mute">Time period</dt><dd className="font-medium">12 months</dd>
              <dt className="text-fg-mute">Turnover falls</dt><dd className="font-medium">1 point (low) to 3 points (high)</dd>
              <dt className="text-fg-mute">Cost per RN separation</dt><dd className="tnum font-medium">{money(v.inputs[2]?.value)} <span className="font-normal text-fg-mute">· NSI, sourced</span></dd>
              <dt className="text-fg-mute">Injuries avoided</dt><dd className="font-medium">one days-away case a year</dd>
            </dl>
            <label className="mt-4 block">
              <div className="flex justify-between text-[12.5px]"><span className="label">Nursing and support headcount</span><b className="tnum">{num(head)}</b></div>
              <input type="range" min={100} max={1000} step={50} value={head} onChange={(e) => setHead(Number(e.target.value))} className="mt-2 w-full accent-brand" aria-label="Nursing and support headcount" />
            </label>
          </div>
        </div>
      </Card>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4 stagger">
        <Stat label="Voluntary turnover, per year" value={money(v.baseline_turnover_cost)} tone="crit" sub={`${num(v.headcount * turnoverRate)} quits × cost per RN turnover`} />
        <Stat label="Days-away staff injuries, per year" value={money(v.baseline_injury_cost)} tone="crit" sub={`${num(v.headcount * injuryRate, 1)} cases × cost per case`} />
        <Stat label="Value if it helps a little" value={<span className="text-[22px]">{money(v.low)}<span className="text-fg-mute font-normal text-[14px]"> to </span>{money(v.high)}</span>} tone="brand" sub={`per ${site}, per year`} />
      </div>

      <div className="mt-6 grid grid-cols-1 gap-6 xl:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
        <Card className="min-w-0">
          <CardHeader title="Unit costs" sub="Every input has a source or is marked as an assumption or client-entered. Edit any value; the board and this page recompute."
            right={<CsvButton filename="unit_costs.csv" rows={() => Object.entries(costs.data!).map(([k, c]) => ({ key: k, label: c.label, value: c.value, unit: c.unit, kind: c.kind, source: c.source, note: c.note }))} />} />
          {Object.entries(costs.data).map(([k, c]) => <CostRow key={k + c.value} k={k} c={c} onSave={save} />)}
        </Card>
        <Card className="min-w-0 self-start">
          <CardHeader title="Sector inputs" />
          <ul className="space-y-3 text-[12.5px]">
            {v.inputs.slice(0, 2).map((i) => <li key={i.label}><b>{i.label}: {(i.value * 100).toFixed(1)}%</b><div className="text-fg-mute">{i.source}</div></li>)}
          </ul>
        </Card>
      </div>
    </div>
  )
}
