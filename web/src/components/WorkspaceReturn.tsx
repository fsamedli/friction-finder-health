import { useEffect } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { accountFetch } from '../lib/account'
import { useAccount } from './AccountGate'

// Keep navigation on this device separate for each verified person and workspace.
// Only product paths are remembered. Questions, callback values and form inputs are omitted.
export default function WorkspaceReturn() {
  const account = useAccount()
  const {pathname} = useLocation()
  const navigate = useNavigate()
  const actor = account?.identity.user
  const member = account?.member
  useEffect(() => {
    if (!actor || !member) {
      if (pathname === '/signin') navigate('/', {replace:true})
      return
    }
    const key = 'ff.return.'+actor+'.'+member.id
    const isPage = (value:string) => /^\/(?:investigate(?:\/\d+)?|plans(?:\/[a-zA-Z0-9_-]+)?|review(?:\/[a-zA-Z0-9_-]+)?|ask|insights)?$/.test(value)
    if (pathname !== '/signin') {
      if (isPage(pathname)) {
        try { localStorage.setItem(key, pathname) } catch { /* private browsing */ }
      }
      return
    }
    let live = true
    async function resume() {
      let next = '/'
      try { next = localStorage.getItem(key) || '/' } catch { /* private browsing */ }
      if (!isPage(next)) next = '/'
      const team = next.match(/^\/investigate\/(\d+)$/)
      if (team && member?.role === 'manager' && !member.teams.includes(Number(team[1]))) next = '/investigate'
      const plan = next.match(/^\/(?:plans|review)\/([a-zA-Z0-9_-]+)$/)
      if (plan) {
        const exists = await accountFetch('/api/plans/'+plan[1]).catch(()=>null)
        if (!exists?.ok) next = '/plans'
      }
      if (live) navigate(next, {replace:true})
    }
    void resume()
    return () => { live = false }
  }, [actor, member, pathname, navigate])
  return null
}
