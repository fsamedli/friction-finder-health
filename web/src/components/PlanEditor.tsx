import { useAccount } from './AccountGate'
import { accountFetch, rehearsalKey } from '../lib/account'
import { useEffect, useMemo, useRef, useState } from 'react'
import { ClipboardPlus, RefreshCw } from 'lucide-react'
import { api, type Kpi, type Plan, type PlanAction, type PlanDraft } from '../lib/api'
import { longDate } from '../lib/format'
import { KPI_SHORT } from '../lib/labels'
import { useFunctions, useStore } from '../lib/store'
import { Badge, Button, Card, CardHeader, Details, Provenance, StateNote } from './ui'

/** Review date rule, the same one api/main.py `_default_review` applies when none is sent: operating data is monthly,
 *  so the review is the last day of the second full month after the start (Sept 21 -> Nov 30). Display only. */
export function defaultReview(start: string): string {
  const [y, m] = start.split('-').map(Number)
  const d = new Date(Date.UTC(y, m - 1 + 3, 1) - 864e5)
  return d.toISOString().slice(0, 10)
}

export interface DraftSeed {
  team_id: number; team_label: string; kpi: Kpi; item: string; focus: string; obstacle: string; actions: PlanAction[]; start: string
  owner?: string; measure?: string; success?: string; baseline?: string; assumptions?: string[]; finding?: string; rationale?: string
  review?: string; evidence_ids?: string[]; investigation_id?: string | null
}

export function seedFromDraft(d: PlanDraft, investigation_id?: string | null): DraftSeed {
  return { team_id: d.team_id, team_label: d.team_label, kpi: d.kpi, item: d.item, focus: d.focus, obstacle: d.obstacle, actions: d.actions,
    start: d.start, review: d.review, owner: d.owner, measure: d.measure, success: d.success, baseline: d.baseline, assumptions: d.assumptions,
    finding: d.finding, rationale: d.rationale, evidence_ids: d.evidence_ids, investigation_id: investigation_id ?? null }
}

const rid = () => (typeof crypto !== 'undefined' && 'randomUUID' in crypto ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`)
const KEY = (team: number) => rehearsalKey(`ff.draft.${team}`)

/** A drafted plan the manager edits and approves. Approval is the manager's: one click, blocked while saving, and a
 *  request id made once per draft so a double click cannot record two plans. The draft is kept in this browser until
 *  it is approved, so an error or a reload never loses the manager's edits. */
export default function PlanEditor({ seed, onSaved, title = 'Draft action plan' }: { seed: DraftSeed; onSaved: (p: Plan) => void; title?: string }) {
  const { meta } = useStore()
  const account=useAccount()
  const workspace = account?.member.id
  const [draftRevision,setDraftRevision]=useState<number | null>(account?null:0)
  const [draftMessage,setDraftMessage]=useState('')
  const [savingDraft,setSavingDraft]=useState(false)
  const saved = useMemo(() => { if(account)return null; try { const v = localStorage.getItem(KEY(seed.team_id)); return v ? JSON.parse(v) : null } catch { return null } }, [seed.team_id,account])
  const [obstacle, setObstacle] = useState<string>(saved?.obstacle ?? seed.obstacle)
  const [actions, setActions] = useState<PlanAction[]>(saved?.actions ?? seed.actions)
  const [owner, setOwner] = useState<string>(saved?.owner ?? seed.owner ?? '')
  const [measure, setMeasure] = useState<string>(saved?.measure ?? seed.measure ?? '')
  const [success, setSuccess] = useState<string>(saved?.success ?? seed.success ?? '')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [check, setCheck] = useState<{ existing: Plan[]; explanation: string } | null>(null)
  const [regen, setRegen] = useState<{ busy: boolean; mode?: 'model' | 'rules'; note?: string; error?: string } | null>(null)
  const [checkErr, setCheckErr] = useState<string | null>(null)
  const [replaceTasks, setReplaceTasks] = useState(false)
  const [invalid, setInvalid] = useState<Record<string, string>>({})
  const submitting = useRef(false)
  const [requestId,setRequestId] = useState<string>(()=>saved?.request_id ?? rid())
  const review = seed.review ?? defaultReview(seed.start)

  const [dirty, setDirty] = useState<boolean>(!!saved)
  useEffect(() => {  // only the manager's own edits are kept, never an untouched prefill
    if (!dirty || account) return
    try { localStorage.setItem(KEY(seed.team_id), JSON.stringify({ obstacle, actions, owner, measure, success, request_id: requestId })) } catch { /* private mode */ }
  }, [account, dirty, seed.team_id, obstacle, actions, owner, measure, success, requestId])
  useEffect(()=>{
    if(!workspace)return
    let live=true
    accountFetch('/api/drafts/'+seed.team_id).then(async r=>{
      if(!r.ok)throw Error('Could not load the saved draft.')
      const {payload,revision}=await r.json()
      if(!live)return
      if(payload){
        if(typeof payload.obstacle==='string')setObstacle(payload.obstacle)
        if(Array.isArray(payload.actions) && payload.actions.every((a:PlanAction)=>a && typeof a.text==='string' && typeof a.owner==='string' && typeof a.due==='string'))setActions(payload.actions)
        if(typeof payload.owner==='string')setOwner(payload.owner)
        if(typeof payload.measure==='string')setMeasure(payload.measure)
        if(typeof payload.success==='string')setSuccess(payload.success)
        if(typeof payload.request_id==='string' && payload.request_id)setRequestId(payload.request_id)
      }
      setDraftRevision(revision)
    }).catch(e=>{if(live)setErr(e.message)})
    return ()=>{live=false}
  },[workspace,seed.team_id])
  const draftPayload=JSON.stringify({obstacle,actions,owner,measure,success,request_id:requestId})
  const latestDraft=useRef(draftPayload)
  const failedDraft=useRef('')
  const writing=useRef(false)
  useEffect(()=>{latestDraft.current=draftPayload},[draftPayload])
  async function saveDraft(){
    if(writing.current || submitting.current || draftRevision===null)return
    writing.current=true
    setSavingDraft(true);setErr(null)
    try{
      const r=await accountFetch('/api/drafts/'+seed.team_id,{method:'PUT',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({revision:draftRevision,payload:JSON.parse(draftPayload)})})
      const data=await r.json();if(!r.ok)throw Error(data.detail)
      setDraftRevision(data.revision);setDirty(latestDraft.current!==draftPayload);setDraftMessage('Draft saved');failedDraft.current=''
    }catch(e){failedDraft.current=draftPayload;setErr((e as Error).message)}finally{writing.current=false;setSavingDraft(false)}
  }
  const saveRef=useRef(saveDraft)
  useEffect(()=>{saveRef.current=saveDraft})
  useEffect(()=>{
    if(!account || !dirty || busy || savingDraft || draftRevision===null || failedDraft.current===draftPayload)return
    const timer=setTimeout(()=>void saveRef.current(),850)
    return ()=>clearTimeout(timer)
  },[account,dirty,draftPayload,busy,savingDraft,draftRevision])
  const fns = useFunctions()
  const v08 = !!fns?.length
  useEffect(() => {
    if (!v08) return
    let live = true
    api.planCheck(seed.team_id, seed.kpi, seed.start).then((c) => { if (live) setCheck(c) }).catch((e) => { if (live) setCheckErr(String(e.message)) })
    return () => { live = false }
  }, [v08, seed.team_id, seed.kpi, seed.start])

  const edits = () => {
    const out: { field: string; from: string; to: string }[] = []
    const cmp = (field: string, a: string | undefined, b: string) => { if ((a ?? '') !== b) out.push({ field, from: a ?? '', to: b }) }
    cmp('obstacle', seed.obstacle, obstacle); cmp('owner', seed.owner, owner); cmp('measure', seed.measure, measure); cmp('success', seed.success, success)
    actions.forEach((a, i) => { const s = seed.actions[i]; cmp(`action ${i + 1}`, s?.text, a.text); cmp(`action ${i + 1} owner`, s?.owner, a.owner); cmp(`action ${i + 1} due`, s?.due, a.due) })
    return out
  }
  const approve = async () => {
    if (submitting.current || regen?.busy) return
    const errors: Record<string, string> = {}
    if (!obstacle.trim()) errors.obstacle = 'Name the obstacle you want to test.'
    actions.forEach((a, i) => {
      if (a.text.trim().length < 3) errors[`task-${i}`] = 'Use at least 3 characters for this task.'
      if (!/^\d{4}-\d{2}-\d{2}$/.test(a.due) || !Number.isFinite(Date.parse(a.due))) errors[`due-${i}`] = 'Choose a valid due date.'
    })
    setInvalid(errors)
    if (Object.keys(errors).length) { setErr('Check the marked fields'); return }
    submitting.current = true
    setBusy(true); setErr(null)
    try {
      const p = await api.createPlan({
        ...(account?{draft_revision:draftRevision}:{}), team_id: seed.team_id, item: seed.item, kpi: seed.kpi, obstacle, focus: seed.focus || meta?.items[seed.item] || seed.item,
        actions: actions.filter((a) => a.text.trim()), start: seed.start, review, status: 'approved', note: 'Approved in the app',
        owner, measure, success, baseline: seed.baseline, assumptions: seed.assumptions, finding: seed.finding, rationale: seed.rationale,
        evidence_ids: seed.evidence_ids, investigation_id: seed.investigation_id ?? null, request_id: requestId, edits: edits(),
      })
      if(!account) try { localStorage.removeItem(KEY(seed.team_id)) } catch { /* private mode */ }
      onSaved(p)
    } catch (e) { setErr(String((e as Error).message)) } finally { submitting.current = false; setBusy(false) }
  }
  const set = (i: number, k: keyof PlanAction, v: string) => { setDirty(true); setActions((a) => a.map((x, j) => (j === i ? { ...x, [k]: v } : x))) }
  /** The other half of the loop (Prof. Hall, Oct 21): not happy with the draft? Edit the obstacle and regenerate the actions
   *  from it. Owner, measure and success criterion the manager already edited are kept; the owner is refilled from the
   *  ownership directory only when they had not touched it. */
  const regenerate = async () => {
    if (regen?.busy || submitting.current || !obstacle.trim()) return
    setReplaceTasks(false)
    setRegen({ busy: true })
    try {
      const r = await api.regenerate({ team_id: seed.team_id, obstacle: obstacle.trim(), kpi: seed.kpi, start: seed.start })
      setDirty(true)
      setActions(r.actions.map((a) => ({ text: a.text, owner: a.owner, due: a.due })))
      if (!owner.trim() || owner === (seed.owner ?? '') || owner === 'Owner needed') setOwner(r.owner)
      setRegen({ busy: false, mode: r.mode, note: r.notes.join('; ') })
    } catch (e) { setRegen({ busy: false, error: String((e as Error).message) }) }
  }
  const requestRegeneration = () => {
    if (JSON.stringify(actions) !== JSON.stringify(seed.actions)) setReplaceTasks(true)
    else void regenerate()
  }
  if(account && draftRevision===null)return <p role="status">{err || 'Loading your draft…'}</p>
  const fieldError = (key: string) => invalid[key] ? <p id={`error-${key}`} className="mt-1 text-[13px] text-crit-700">{invalid[key]}</p> : null
  const input = 'min-w-0 rounded-lg border border-border-strong bg-surface px-3 py-2 text-[15px] leading-relaxed focus:outline-none focus:ring-4 focus:ring-brand/10 disabled:bg-canvas'
  return (
    <Card>
      <CardHeader title={title} sub={`${seed.team_label} · Review the tasks, then approve. Nothing is sent.`} right={<Provenance kind="person" />} />
      <fieldset disabled={busy || savingDraft || !!regen?.busy}>
      <label className="block"><span className="label">Obstacle to test</span>
        <textarea rows={2} value={obstacle} aria-invalid={!!invalid.obstacle} aria-describedby={invalid.obstacle ? 'error-obstacle' : undefined} onChange={(e) => { setDirty(true); setObstacle(e.target.value) }} className={`mt-1 w-full ${input} font-medium`} /></label>
      {fieldError('obstacle')}
      <p className="mt-2 text-[13px] text-fg-mute">Focus item: {seed.focus || meta?.items[seed.item] || seed.item.toUpperCase()} · KPI to watch: {KPI_SHORT[seed.kpi]}</p>
      <p className="mt-1 text-[14px] font-medium">Starts {longDate(seed.start).replace(', 2026', '')}, reviewed {longDate(review)} <span className="font-normal text-fg-mute">· two full months of operating data</span></p>
      <div className="mt-4 grid grid-cols-1 gap-4 md:grid-cols-2">
        <label className="block"><span className="label">Plan owner</span><textarea rows={2} aria-label="Plan owner" value={owner} onChange={(e) => { setDirty(true); setOwner(e.target.value) }} placeholder="Owner needed" className={`mt-1 w-full ${input}`} /></label>
        <label className="block"><span className="label">Operational measure</span><textarea rows={2} aria-label="Operational measure" value={measure} onChange={(e) => { setDirty(true); setMeasure(e.target.value) }} className={`mt-1 w-full ${input}`} /></label>
        <label className="block md:col-span-2"><span className="label">Success criterion</span><textarea rows={2} aria-label="Success criterion" value={success} onChange={(e) => { setDirty(true); setSuccess(e.target.value) }} className={`mt-1 w-full ${input}`} /></label>
      </div>
      {seed.baseline && <p className="mt-2 text-[12.5px] text-fg-mute">Baseline: {seed.baseline}</p>}
      <div className="mt-4 space-y-2">
        <div className="label">Actions</div>
        {actions.map((a, i) => (
          <div key={i} className="rounded-xl border border-border bg-canvas/50 p-4">
            <label className="block"><span className="label">Task {i + 1}</span><textarea rows={3} aria-label={`Action ${i + 1}`} value={a.text} aria-invalid={!!invalid[`task-${i}`]} aria-describedby={invalid[`task-${i}`] ? `error-task-${i}` : undefined} onChange={(e) => set(i, 'text', e.target.value)} className={`mt-1 w-full ${input}`} /></label>
            {fieldError(`task-${i}`)}
            <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-[minmax(0,1fr)_180px]">
              <label className="block"><span className="label">Responsible person</span><textarea rows={2} aria-label={`Action ${i + 1} owner`} value={a.owner} onChange={(e) => set(i, 'owner', e.target.value)} className={`mt-1 w-full ${input}`} /></label>
              <label className="block"><span className="label">Due date</span><input aria-label={`Action ${i + 1} due date`} type="date" value={a.due} aria-invalid={!!invalid[`due-${i}`]} onChange={(e) => set(i, 'due', e.target.value)} className={`mt-1 w-full ${input}`} />{fieldError(`due-${i}`)}</label>
            </div>
          </div>
        ))}
      </div>
      </fieldset>
      {seed.finding && <div className="mt-4"><Details summary="Evidence behind this draft"><p className="text-[14px] text-fg-soft">{seed.finding}</p></Details></div>}
      {seed.assumptions && seed.assumptions.length > 0 && (
        <div className="mt-4"><div className="label">Assumptions</div><ul className="mt-1 list-disc pl-5 text-[12.5px] text-fg-soft">{seed.assumptions.map((x) => <li key={x}>{x}</li>)}</ul></div>
      )}
      <div className="mt-4">
        {check && check.existing.length > 0 && (
          <StateNote kind="fallback" title={`An existing plan covers this team${check.existing.length > 1 ? ` (${check.existing.length})` : ''}`}>
            {check.explanation} {check.existing.map((p) => `${p.team_label ?? ''} · ${p.obstacle} · ${longDate(p.start)} → ${longDate(p.review)}`).join('; ')}
          </StateNote>
        )}
        {check && check.existing.length === 0 && <p className="text-[12.5px] text-fg-mute"><Badge tone="brand">Checked</Badge> {check.explanation}</p>}
        {(checkErr || (fns && !v08)) && <p className="text-[12.5px] text-fg-mute">The existing-plan check is unavailable on this server{checkErr ? ` (${checkErr})` : ''}.</p>}
      </div>
      {err && <p role="alert" className="mt-3 text-[13px] text-crit-700">Not saved: {err}. Your edits are kept; try again.</p>}
      {regen && !regen.busy && (regen.error
        ? <p role="alert" className="mt-3 text-[13px] text-crit-700">Could not regenerate: {regen.error}. Your draft is unchanged.</p>
        : <p className="mt-3 flex flex-wrap items-center gap-2 text-[12.5px] text-fg-mute"><Badge tone={regen.mode === 'model' ? 'ai' : 'neutral'}>{regen.mode === 'model' ? 'AI-written · checked' : 'Templated · rules mode'}</Badge> Regenerated from the obstacle you typed. {regen.note}</p>)}
      {replaceTasks && <div role="alert" className="mt-4 rounded-xl border border-warn-100 bg-warn-50 p-4 text-[14px]">
        <p className="font-medium">Replace your edited tasks?</p><p className="mt-1 text-fg-soft">Regeneration replaces task text, responsible people and due dates. Your plan owner, measure and success criterion stay.</p>
        <div className="mt-3 flex flex-wrap gap-2"><Button variant="secondary" onClick={() => setReplaceTasks(false)}>Keep my tasks</Button><Button variant="decide" onClick={regenerate}>Replace tasks and regenerate</Button></div>
      </div>}
      <div className="mt-5 flex flex-wrap items-center gap-3">
        {account && <><Button variant="secondary" onClick={saveDraft} disabled={busy || savingDraft}>{savingDraft?'Saving…':'Save private draft'}</Button><span role="status">{dirty?'Unsaved changes':draftMessage}</span></>}
        <Button variant="decide" onClick={approve} disabled={busy || savingDraft || !!regen?.busy || replaceTasks || !obstacle.trim()} icon={<ClipboardPlus size={15} />}>{busy ? 'Saving…' : 'Approve plan'}</Button>
        <Button variant="secondary" onClick={requestRegeneration} disabled={busy || regen?.busy || !obstacle.trim()} icon={<RefreshCw size={15} className={regen?.busy ? 'animate-spin' : undefined} />}>{regen?.busy ? 'Regenerating…' : 'Edit and regenerate'}</Button>
        <span role="status" className="text-[13px] text-fg-mute">{busy ? 'Recording your approval…' : dirty ? 'Draft edits kept in this browser. Approval opens the checklist.' : 'Approval records your edits and opens the checklist.'}</span>
      </div>
    </Card>
  )
}
