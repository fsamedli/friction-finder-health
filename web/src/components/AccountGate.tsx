import { createContext, useContext, useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom'
import type { SupabaseClient } from '@supabase/supabase-js'
import { ArrowLeft, ArrowRight } from 'lucide-react'
import { accountFetch, connect, loginAddress, selectRehearsal, selectWorkspace, type Identity, type Membership } from '../lib/account'

type Account = {
  identity: Identity
  member: Membership
  change: (id: string) => void
  logout: () => Promise<void>
  rename: (name:string) => Promise<string>
  changePassword: (current:string, next:string) => Promise<void>
}
type Mode = 'loading' | 'demo' | 'signin' | 'ready' | 'empty' | 'error'
const Context = createContext<Account | null>(null)
export const useAccount = () => useContext(Context)

// Rehearsal includes the settings walkthrough. Member workspaces enforce the assigned role.
export function useCanOpenSettings() {
  const account = useAccount()
  return !account || account.member.role === 'admin'
}

export default function AccountGate({children}: {children: ReactNode}) {
  const route = useLocation()
  const navigate = useNavigate()
  const [mode, setMode] = useState<Mode>('loading')
  const [client, setClient] = useState<SupabaseClient | null>(null)
  const [uid, setUid] = useState('')
  const [identity, setIdentity] = useState<Identity | null>(null)
  const [member, setMember] = useState<Membership | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [signingOut, setSigningOut] = useState(false)
  const [logoutError, setLogoutError] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [reset, setReset] = useState(false)
  const [notice, setNotice] = useState('')
  // Read the callback before the Auth client consumes its one-time fragment.
  const [callback] = useState(() => {
    const params = new URLSearchParams(location.hash.slice(1))
    const query = new URLSearchParams(location.search)
    if (['/', '/auth/callback'].includes(location.pathname) && (params.has('error') || query.has('error'))) return 'expired'
    if (location.pathname !== '/auth/callback') return null
    if (['invite','recovery'].includes(params.get('type') || '') || query.has('code')) return 'setup'
    return 'missing'
  })
  useEffect(() => {
    let live = true
    async function configure() {
      const res = await fetch('/api/auth/config')
      if (!res.ok) throw Error('Workspace configuration is unavailable.')
      const cfg = await res.json()
      if (!live) return
      if (cfg.mode === 'demo') { selectRehearsal(cfg.rehearsal || ''); setMode('demo') }
      else if (cfg.mode === 'supabase') setClient(connect(cfg.url, cfg.key))
      else throw Error('Unknown workspace configuration.')
    }
    configure().catch(e => { if (live) { setError(e.message); setMode('error') } })
    return () => { live = false }
  }, [])
  useEffect(() => {
    if (!client) return
    const {data} = client.auth.onAuthStateChange((event, session) => {
      const id = session?.user.id || ''
      setUid(id)
      if (!id) {
        if (event === 'SIGNED_OUT') sessionStorage.removeItem('ff.password-setup')
        selectWorkspace('')
        setIdentity(null)
        setMember(null)
        setReset(false)
        setMode('signin')
      } else if (event === 'PASSWORD_RECOVERY' || (location.pathname === '/auth/callback' &&
        (callback === 'setup' || (callback === 'missing' && sessionStorage.getItem('ff.password-setup') === id)))) {
        // Supabase consumes the one-time fragment before the user sets their password.
        // Store only the account id so refreshing this tab can resume the form.
        sessionStorage.setItem('ff.password-setup', id)
        setReset(true)
      }
    })
    return () => data.subscription.unsubscribe()
  }, [client, callback])
  useEffect(() => {
    if (!uid) return
    let live = true
    let generation = 0
    async function load(version:number) {
      const r = await accountFetch('/api/session')
      if (!r.ok) throw Error('Could not load your workspace.')
      const info: Identity = await r.json()
      if (!live || version !== generation || info.user !== uid) return
      const preferred = sessionStorage.getItem('ff.workspace.'+uid)
      const selected = info.memberships.find(x => x.id === preferred) || info.memberships[0]
      setIdentity(info)
      selectWorkspace(selected?.id || '')
      setMember(selected || null)
      setMode(selected ? 'ready' : 'empty')
    }
    const refresh = () => {
      const version = ++generation
      load(version).catch(e => { if (live && version === generation) { setError(e.message); setMode('error') } })
    }
    refresh()
    window.addEventListener('focus', refresh)
    window.addEventListener('ff-membership-changed', refresh)
    return () => {
      live = false
      window.removeEventListener('focus', refresh)
      window.removeEventListener('ff-membership-changed', refresh)
    }
  }, [uid])
  async function logout() {
    if (!client || signingOut) return
    setSigningOut(true)
    try {
      const result = await client.auth.signOut({scope:'local'})
      if (result.error) throw result.error
      window.location.replace('/welcome')
    } catch (e) {
      setLogoutError((e as Error).message)
      setSigningOut(false)
    }
  }
  if (signingOut) return <main className="ff-public ff-form-main"><p role="status">Signing out…</p></main>
  if (mode === 'demo') return <>{children}</>
  if (mode === 'signin' && route.pathname === '/' && callback !== 'expired') return <Navigate to="/welcome" replace />
  if (mode === 'ready' && identity?.user === uid && member && !reset && client) {
    const account: Account = {
      identity, member, logout,
      async rename(name) {
        const response = await accountFetch('/api/profile', {method:'PATCH', headers:{'Content-Type':'application/json'}, body:JSON.stringify({name})})
        if (!response.ok) throw Error('Could not save your display name.')
        const profile = await response.json()
        setIdentity(i => i ? {...i, name:profile.name} : i)
        return profile.name
      },
      async changePassword(current, next) {
        const session = await client.auth.getUser()
        const address = session.data.user?.email
        if (session.error || !address || session.data.user?.id !== uid) throw Error('Sign in again before changing your password.')
        // Some Auth installations only enforce current_password when a provider
        // setting is enabled. A fresh password login verifies this field in both modes.
        const verified = await client.auth.signInWithPassword({email:address, password:current})
        if (verified.error || verified.data.user?.id !== uid) throw Error('Could not verify your current password.')
        const result = await client.auth.updateUser({password:next, current_password:current})
        if (result.error) throw result.error
      },
      change(id) {
        if (identity.memberships.some(m => m.id === id)) {
          sessionStorage.setItem('ff.workspace.'+uid,id)
          location.assign('/')
        }
      },
    }
    return <Context.Provider value={account}><div key={uid+member.id}>{logoutError && <p className="p-3 text-crit-700" role="alert">{logoutError}</p>}{children}</div></Context.Provider>
  }
  const inviting = reset && !!uid
  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!client || busy) return
    setBusy(true); setError(''); setNotice('')
    try {
      if (inviting) {
        const result = await client.auth.updateUser({password})
        if (result.error) throw result.error
        sessionStorage.removeItem('ff.password-setup')
        navigate('/', {replace:true}); setReset(false)
      } else {
        const result = await client.auth.signInWithPassword({email:loginAddress(email), password})
        if (result.error) throw result.error
        if (route.pathname === '/auth/callback') navigate('/', {replace:true})
      }
      setPassword('')
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  async function recover() {
    if (!client || busy) return
    if (email.trim() && (!email.includes('@') || email.trim().toLowerCase().endsWith('@users.frictionfixer.invalid'))) { setError('For a username account, contact your workspace administrator for help with your password.'); return }
    if (!email.trim()) { setError('Enter your email first.'); return }
    setBusy(true); setError(''); setNotice('')
    try {
      const result = await client.auth.resetPasswordForEmail(email.trim(), {redirectTo:location.origin+'/auth/callback'})
      if (result.error?.code === 'email_address_not_authorized') {
        throw Error('This workspace cannot send a reset email to that address yet. Contact your workspace administrator.')
      }
      if (result.error) throw result.error
      setNotice('Check your inbox for a password reset link. If it does not arrive, contact your workspace administrator.')
    } catch(e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  const title = inviting ? 'Set your password' : mode === 'empty' ? 'Workspace access pending' : mode === 'loading' ? 'Opening workspace…' : mode === 'error' ? 'Workspace unavailable' : 'Sign in'
  const expired = mode === 'signin' && (callback === 'expired' || (route.pathname === '/auth/callback' && callback === 'missing'))
  return <div className="ff-public"><main className="ff-form-main ff-auth"><section className="ff-form-box">
    <Link className="ff-back" to="/welcome"><ArrowLeft size={15}/> Back to Friction Fixer</Link>
    <img className="ff-auth-brand" src="/friction-fixer.png" alt="Friction Fixer" width="680" height="130"/>
    <h1>{title}</h1>
    {expired && <p role="status">This setup link is unavailable. Enter your email and choose Forgot password to request a fresh link.</p>}
    {(inviting || mode === 'signin') && <form onSubmit={submit} className="ff-auth-fields">
      {!inviting && <label>Email or username<input type="text" autoCapitalize="none" spellCheck={false} autoComplete="username" required value={email} onChange={e=>setEmail(e.target.value)}/></label>}
      <label>{inviting ? 'New password (12 characters minimum)' : 'Password'}<input type="password" autoComplete={inviting?'new-password':'current-password'} minLength={inviting?12:1} required value={password} onChange={e=>setPassword(e.target.value)}/></label>
      <button disabled={busy} className="ff-primary">{busy ? 'Please wait…' : inviting ? 'Save password' : 'Sign in'} <ArrowRight size={16}/></button>
      {!inviting && <button type="button" disabled={busy} className="ff-back underline" onClick={recover}>Forgot password?</button>}
    </form>}
    {(mode === 'signin' && !inviting || mode === 'empty') && <div className="mt-6 border-t border-border pt-4 text-sm">
      {mode === 'empty' ? 'Your account needs a workspace assignment.' : 'New to this workspace?'}{' '}
      <Link className="font-semibold underline" to="/request/invitation">Request an invitation</Link>
    </div>}
    {error && <p className="ff-alert" role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {logoutError && <p role="alert">{logoutError}</p>}
    {mode === 'error' && <button className="ff-secondary" onClick={()=>location.reload()}>Try again</button>}
    {(mode === 'empty' || mode === 'error') && uid && <button className="ff-back underline" onClick={logout}>Sign out</button>}
  </section></main></div>
}
