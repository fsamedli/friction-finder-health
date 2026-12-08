import { useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { connect, loginAddress } from '../lib/account'
import './welcome.css'

export default function AdminJoin() {
  const [token] = useState(() => new URLSearchParams(location.hash.slice(1)).get('invite') || '')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [created, setCreated] = useState(false)
  const [error, setError] = useState('')
  const complete = /^[A-Za-z0-9_-]{43}$/.test(token)

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (busy || created) return
    setBusy(true)
    setError('')
    try {
      const cfg = await fetch('/api/auth/config').then(r => r.json())
      if (cfg.mode !== 'supabase') throw Error('Open the invitation on the member website.')
      const result = await fetch('/api/admin-join', {
        method: 'POST', headers: {'Content-Type':'application/json'},
        body: JSON.stringify({token, username, password}),
      })
      if (!result.ok) {
        const body = await result.json().catch(() => ({}))
        throw Error(typeof body.detail === 'string' ? body.detail : 'Could not complete setup. Try again.')
      }
      setCreated(true)
      const { error: signInError } = await connect(cfg.url, cfg.key).auth.signInWithPassword({
        email: loginAddress(username), password,
      })
      if (signInError) throw Error('Your account is ready. Sign in with the username and password you chose.')
      window.location.replace('/')
    } catch (e) {
      setError(e instanceof TypeError ? 'Could not confirm the connection. If you already submitted, try signing in.' : (e as Error).message)
    } finally {
      setPassword('')
      setBusy(false)
    }
  }

  return <main className="ff-public ff-form-main ff-auth"><section className="ff-form-box">
    <img className="ff-auth-brand" src="/friction-fixer.png" alt="Friction Fixer" width="680" height="130"/>
    <h1>{created ? 'Account created' : complete ? 'Join Lanford Health' : 'Invitation needed'}</h1>
    {complete && !created ? <>
      <p>Your account will have administrator access to the team’s shared plans, workspace settings and member directory.</p>
      <form onSubmit={submit}>
        <label>Username<input autoComplete="username" autoCapitalize="none" spellCheck={false} required
          pattern="[A-Za-z0-9_]{3,32}" minLength={3} maxLength={32} aria-describedby="username-help"
          value={username} onChange={e=>setUsername(e.target.value)}/></label>
        <small id="username-help">Use 3–32 letters, numbers or underscores.</small>
        <label>Password<input autoComplete="new-password" type="password" required minLength={12}
          aria-describedby="password-help" value={password} onChange={e=>setPassword(e.target.value)}/></label>
        <small id="password-help">A few memorable words work. Use at least 12 characters.</small>
        <button className="ff-primary" disabled={busy}>{busy ? 'Opening workspace…' : 'Create my admin account'}</button>
      </form>
    </> : !complete && <p>Open the complete private link from your workspace administrator.</p>}
    {error && <p role="alert" className="ff-alert">{error}</p>}
    <Link className="ff-back mt-5 underline" to="/signin">Sign in to an existing account</Link>
  </section></main>
}
