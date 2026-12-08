import { createClient, type SupabaseClient } from '@supabase/supabase-js'

export type Membership = { id: string; name: string; role: 'manager' | 'hr' | 'admin'; teams: number[] }
export type Identity = { user: string; name: string; memberships: Membership[] }
let client: SupabaseClient | null = null
let workspace = ''
let rehearsal = ''
export function loginAddress(login: string) {
  const value = login.trim()
  return value.includes('@') ? value : value.toLowerCase() + '@users.frictionfixer.invalid'
}
export function selectRehearsal(id: string) { rehearsal = id }
export function rehearsalKey(key: string) { return rehearsal ? 'ff.rehearsal.'+rehearsal+'.'+key : key }
export function connect(url: string, key: string) {
  client ??= createClient(url, key)
  return client
}
export function selectWorkspace(id: string) { workspace = id }
export async function accountFetch(url: string, init: RequestInit = {}) {
  const headers = new Headers(init.headers)
  if (client) {
    const { data, error } = await client.auth.getSession()
    if (error || !data.session) throw new Error('Sign in to continue.')
    headers.set('Authorization', 'Bearer ' + data.session.access_token)
    if (workspace) headers.set('X-Workspace-Id', workspace)
  }
  const res = await fetch(url, { ...init, headers })
  if (client && res.status === 403 && workspace && url !== '/api/session') {
    // Refresh active membership if the server reports this workspace was revoked.
    const body = await res.clone().json().catch(() => null)
    if (body?.detail === 'You do not have access to this workspace.') window.dispatchEvent(new Event('ff-membership-changed'))
  }
  return res
}
