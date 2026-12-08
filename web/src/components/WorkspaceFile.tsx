import { useState, type ComponentPropsWithoutRef } from 'react'
import { accountFetch } from '../lib/account'
import { useAccount } from './AccountGate'

export default function WorkspaceFile({href,children,...props}:ComponentPropsWithoutRef<'a'> & {href:string}) {
  const account=useAccount()
  const [error,setError]=useState('')
  if(!account)return <a href={href} {...props}>{children}</a>
  return <><a href={href} {...props} onClick={async e=>{
    e.preventDefault()
    const download=href.includes('download=true') || href.endsWith('/template')
    const tab=download?null:window.open('about:blank','_blank')
    if(tab)tab.opener=null
    try{
      setError('')
      const r=await accountFetch(href)
      if(!r.ok)throw Error('Could not open this file.')
      const url=URL.createObjectURL(await r.blob())
      if(tab)tab.location.replace(url)
      else{const a=document.createElement('a');a.href=url;a.download=href.endsWith('/template')?'operating-counts.csv':'plan-report.html';a.click()}
      setTimeout(()=>URL.revokeObjectURL(url),60000)
    }catch(e){tab?.close();setError((e as Error).message)}
  }}>{children}</a>{error && <span role="alert">{error}</span>}</>
}
