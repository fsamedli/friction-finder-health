import { useEffect, useState } from 'react'
import { accountFetch } from '../lib/account'
import { Card } from './ui'

type Entry = {id:string; kind:'demo'|'invitation'; name:string; email:string; organization:string; created_at:string}
type Page = {items:Entry[]; more:boolean}

export default function RequestInbox({onInvite}: {onInvite:(email:string)=>void}) {
  const [reviewed, setReviewed] = useState(false)
  const [offset, setOffset] = useState(0)
  const [revision, setRevision] = useState(0)
  const query = reviewed+':'+offset+':'+revision
  const [result, setResult] = useState<{query:string; page:Page}|null>(null)
  const page = result?.query === query ? result.page : null
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    accountFetch('/api/members/requests?reviewed='+reviewed+'&offset='+offset, {signal:controller.signal})
      .then(async r => { if (!r.ok) throw Error('Could not load requests.'); return await r.json() as Page })
      .then(data => { if (!controller.signal.aborted) {setResult({query,page:data});setError('')} })
      .catch(e => { if (!controller.signal.aborted) setError(e.message) })
    return () => controller.abort()
  }, [reviewed, offset, query])
  async function markReviewed(id:string) {
    setBusy(true)
    setError('')
    try {
      const r = await accountFetch('/api/members/requests/'+id+'/review', {method:'POST'})
      if (!r.ok) throw Error('Could not update this request.')
      if (page?.items.length === 1 && offset > 0) setOffset(offset - 25)
      setRevision(v => v + 1)
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  return <Card><div className="flex flex-wrap items-center justify-between gap-3">
    <h2 className="text-lg font-semibold">Demo and invitation requests</h2>
    <label className="text-sm">Show <select aria-label="Show" className="rounded border border-border p-1" value={reviewed?'reviewed':'new'} onChange={e=>{setOffset(0);setReviewed(e.target.value==='reviewed')}}><option value="new">New requests</option><option value="reviewed">Reviewed requests</option></select></label>
  </div>
  {error && <p role="alert" className="mt-3">{error} <button className="underline" onClick={()=>setRevision(v=>v+1)}>Retry</button></p>}
  {!page && !error && <p role="status" className="mt-3 text-sm">Loading requests…</p>}
  {page && !page.items.length && <p className="mt-3 text-sm text-fg-soft">No {reviewed?'reviewed':'new'} requests.</p>}
  <ul className="divide-y divide-border">{page?.items.map(row=><li key={row.id} className="flex flex-wrap justify-between gap-4 py-4 text-sm">
    <div className="min-w-0 break-words"><strong>{row.kind==='demo'?'Demo':'Invitation'} · {row.name}</strong><p>{row.organization} · {new Date(row.created_at).toLocaleDateString()}</p><a className="underline" href={'mailto:'+encodeURIComponent(row.email)}>{row.email}</a></div>
    {!reviewed && <div className="flex flex-wrap items-center gap-3">
      {row.kind==='invitation' && <button className="underline" onClick={()=>onInvite(row.email)}>Prepare invitation</button>}
      <button disabled={busy} className="underline" onClick={()=>markReviewed(row.id)}>Mark reviewed</button>
    </div>}
  </li>)}</ul>
  {(offset>0 || page?.more) && <div className="flex gap-3 text-sm"><button disabled={!offset} className="underline" onClick={()=>setOffset(offset-25)}>Previous</button><button disabled={!page?.more} className="underline" onClick={()=>setOffset(offset+25)}>Next</button></div>}
  </Card>
}
