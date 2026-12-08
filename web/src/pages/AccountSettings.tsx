import { useState, type FormEvent } from 'react'
import { useAccount } from '../components/AccountGate'
import { Card, PageHeader } from '../components/ui'

export default function AccountSettings() {
  const account = useAccount()
  const [name, setName] = useState(account?.identity.name || '')
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  if (!account) return <PageHeader title="Account settings" sub="Available in a signed-in workspace."/>
  const {rename, changePassword} = account
  async function save(event: FormEvent, section: 'name' | 'password') {
    event.preventDefault()
    setBusy(true)
    setNotice('')
    setError('')
    try {
      if (section === 'name') {
        const saved = await rename(name.trim())
        setName(saved)
        setNotice('Display name saved.')
      } else {
        await changePassword(current, next)
        setCurrent('')
        setNext('')
        setNotice('Password updated.')
      }
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  const input = 'mt-1 block w-full rounded-lg border border-border p-2'
  const button = 'rounded-lg bg-brand-700 px-4 py-2 font-semibold text-white disabled:opacity-60'
  return <><PageHeader title="Account settings" sub={account.member.name}/><Card>
    <div className="max-w-md space-y-6">
      <form className="space-y-3" onSubmit={e=>save(e, 'name')}>
        <label className="block">Display name<input required autoComplete="name" maxLength={160} className={input} value={name} onChange={e=>setName(e.target.value)}/></label>
        <button disabled={busy || !name.trim()} className={button}>Save name</button>
      </form>
      <form className="space-y-3 border-t border-border pt-5" onSubmit={e=>save(e, 'password')}>
        <h2 className="font-semibold">Change password</h2>
        <label className="block">Current password<input type="password" required autoComplete="current-password" className={input} value={current} onChange={e=>setCurrent(e.target.value)}/></label>
        <label className="block">New password (12 characters minimum)<input type="password" required minLength={12} autoComplete="new-password" className={input} value={next} onChange={e=>setNext(e.target.value)}/></label>
        <button disabled={busy} className={button}>Update password</button>
      </form>
      {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
    </div>
  </Card></>
}
