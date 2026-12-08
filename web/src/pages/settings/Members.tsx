import { useEffect, useRef, useState, type FormEvent } from 'react'
import { accountFetch, type Membership } from '../../lib/account'
import { useAccount } from '../../components/AccountGate'
import { Card, PageHeader } from '../../components/ui'
import RequestInbox from '../../components/RequestInbox'

type Role = Membership['role']
type Team = {team_id:number; label:string}
type Member = {user_id:string; display_name:string; email:string; role:Role; active:boolean; setup_complete:boolean; team_ids:number[]}
const field = 'mt-1 block w-full rounded-lg border border-border bg-white p-2'
const button = 'rounded-lg bg-brand-700 px-4 py-2 font-semibold text-white disabled:opacity-60'

async function accountJson<T>(url:string, init?:RequestInit):Promise<T> {
  const response = await accountFetch(url,init)
  const data = await response.json()
  if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : 'Check the details and try again.')
  return data
}

function RoleFields({role, setRole, teams, setTeams, options}: {
  role:Role; setRole:(role:Role)=>void; teams:number[]; setTeams:(ids:number[])=>void; options:Team[]
}) {
  return <><label className="block">Role<select aria-label="Role" className={field} value={role} onChange={e=>setRole(e.target.value as Role)}>
    <option value="manager">Manager</option><option value="hr">People analytics</option><option value="admin">Administrator</option></select></label>
    {role==='manager' && <label className="block">Assigned teams<select aria-label="Assigned teams" multiple required className={field} value={teams.map(String)} onChange={e=>setTeams(Array.from(e.target.selectedOptions, o=>Number(o.value)))}>
      {options.map(t=><option key={t.team_id} value={t.team_id}>{t.label}</option>)}</select></label>}</>
}

function EditMember({member, options, done}: {member:Member; options:Team[]; done:()=>void}) {
  const [role,setRole] = useState(member.role)
  const [teams,setTeams] = useState(member.team_ids)
  const [active,setActive] = useState(member.active)
  const [busy,setBusy] = useState(false)
  const [error,setError] = useState('')
  async function save(e:FormEvent) {
    e.preventDefault(); setBusy(true); setError('')
    try {
      await accountJson('/api/members/'+member.user_id, {method:'PUT', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({role,active,teams:role==='manager'?teams:[],previous_role:member.role,previous_active:member.active,previous_teams:member.team_ids})})
      done()
    } catch(e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  return <form className="my-3 max-w-md space-y-3" onSubmit={save}>
    <RoleFields {...{role,setRole,teams,setTeams,options}}/>
    <label className="flex items-center gap-2"><input type="checkbox" checked={active} onChange={e=>setActive(e.target.checked)}/>Workspace access enabled</label>
    <button disabled={busy} className={button}>{busy?'Saving…':'Save access'}</button>
    {error && <p role="alert">{error}</p>}
  </form>
}

export default function Members() {
  const account = useAccount()
  const isAdmin = account?.member.role === 'admin'
  const emailInput = useRef<HTMLInputElement>(null)
  const [email,setEmail] = useState('')
  const [role,setRole] = useState<Role>('manager')
  const [teams,setTeams] = useState<number[]>([])
  const [options,setOptions] = useState<Team[]>([])
  const [members,setMembers] = useState<Member[] | null>(null)
  const [edit,setEdit] = useState('')
  const [link,setLink] = useState<{email:string; url:string} | null>(null)
  const [error,setError] = useState('')
  const [directoryError,setDirectoryError] = useState('')
  const [busy,setBusy] = useState(false)
  const [revision,setRevision] = useState(0)
  useEffect(()=>{
    if (!isAdmin) return
    let live = true
    Promise.all([accountJson<Team[]>('/api/members/teams'), accountJson<Member[]>('/api/members')])
      .then(([rows,directory])=>{if(live){setOptions(rows);setMembers(directory);setDirectoryError('')}})
      .catch(e=>{if(live)setDirectoryError(e.message)})
    return ()=>{live=false}
  },[isAdmin,revision])
  async function invite(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();setBusy(true);setLink(null);setError('')
    const recipient=email.trim()
    try {
      const data=await accountJson<{link:string}>('/api/members/invite',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({email:recipient,role,teams:role==='manager'?teams:[]})})
      setLink({email:recipient,url:data.link})
      setRevision(v=>v+1)
    } catch(e) {setError((e as Error).message)} finally {setBusy(false)}
  }
  async function renew(member:Member) {
    setBusy(true); setError(''); setLink(null)
    try {
      const result = await accountJson<{link:string}>('/api/members/'+member.user_id+'/renew-invitation', {method:'POST'})
      setLink({email:member.email,url:result.link})
    } catch (e) { setError((e as Error).message) } finally {
      setBusy(false)
      emailInput.current?.focus()
    }
  }
  if(!account || !isAdmin) return <p>Workspace administrator access is required.</p>
  return <><PageHeader title="Invitations and requests" sub={account.member.name}/><div className="space-y-5">
    <RequestInbox onInvite={address=>{setEmail(address);setLink(null);setError('');emailInput.current?.focus()}}/>
    <Card><h2 className="mb-4 text-lg font-semibold">Invite a member</h2><form className="max-w-md space-y-4" onSubmit={invite}>
      <label className="block">Email<input ref={emailInput} type="email" autoComplete="off" required className={field} value={email} onChange={e=>{setEmail(e.target.value);setLink(null)}}/></label>
      <RoleFields {...{role,setRole,teams,setTeams,options}}/>
      <button disabled={busy} className={button}>{busy?'Creating invitation…':'Create invitation link'}</button>
      {error && <p role="alert">{error}</p>}
      {link && <label className="block">Share this sign-in link privately with {link.email}<input readOnly className={field} value={link.url} onFocus={e=>e.target.select()}/></label>}
    </form></Card>
    <Card><h2 className="text-lg font-semibold">Workspace members</h2>
      {directoryError && <p role="alert">{directoryError} <button className="underline" onClick={()=>setRevision(v=>v+1)}>Reload members</button></p>}
      {!members && !directoryError && <p role="status">Loading members…</p>}
      <ul className="divide-y divide-border">{members?.map(m=><li key={m.user_id} className="py-4 text-sm">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0 break-words"><strong>{m.display_name}</strong> · {m.role==='hr'?'People analytics':m.role}<p>{m.email} · {m.active?(m.setup_complete?'Active':'Invited'):'Access disabled'}</p></div>
          {m.active && !m.setup_complete && <button className="underline" disabled={busy} onClick={()=>renew(m)}>Renew invitation</button>}
          {m.user_id !== account.identity.user && <button className="underline" onClick={()=>setEdit(edit===m.user_id?'':m.user_id)}>{edit===m.user_id?'Cancel':'Edit access'}</button>}
        </div>
        {edit===m.user_id && <EditMember member={m} options={options} done={()=>{setEdit('');setRevision(v=>v+1)}}/>}
      </li>)}</ul>
    </Card></div></>
}
