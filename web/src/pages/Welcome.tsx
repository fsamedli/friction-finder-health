import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { ArrowDown, ArrowRight, ArrowUpRight, Check, PanelTop, ScanLine, ListChecks, ArrowLeft, Activity } from 'lucide-react'
import product from '../content/product.json'
import SignalField from '../components/SignalField'
import './welcome.css'

type RequestKind = 'demo' | 'invitation'
const steps = [ScanLine, Activity, ListChecks]

function Brand({ onNavy = false }: { onNavy?: boolean }) {
  return <a href="/welcome" className="ff-brand" aria-label="Friction Fixer home">
    <img src={onNavy ? '/friction-fixer-navy.png' : '/friction-fixer.png'} alt="Friction Fixer" width="680" height="130" />
  </a>
}

export default function Welcome({kind}: {kind?: RequestKind}) {
  const [mode, setMode] = useState<'loading' | 'demo' | 'supabase' | 'error'>('loading')
  const [sampleUrl, setSampleUrl] = useState('')
  const [signedIn, setSignedIn] = useState(false)
  useEffect(() => {
    let live = true
    async function loadEntrance() {
      const response = await fetch('/api/auth/config')
      if (!response.ok) throw Error()
      const config = await response.json()
      if (config.mode !== 'demo' && config.mode !== 'supabase') throw Error()
      if (!live) return
      setMode(config.mode)
      setSampleUrl(config.rehearsal_url || '')
      if (config.mode === 'supabase') {
        const { connect } = await import('../lib/account')
        const { data } = await connect(config.url, config.key).auth.getSession()
        if (live) setSignedIn(Boolean(data.session))
      }
    }
    loadEntrance().catch(() => { if (live) setMode('error') })
    return () => { live = false }
  }, [])
  useEffect(() => {
    document.title = (kind === 'demo' ? 'Request a demo' : kind === 'invitation' ? 'Request an invitation' : product.tagline) + ' · Friction Fixer'
    const section = document.getElementById(window.location.hash.slice(1))
    if (section) section.scrollIntoView()
    else window.scrollTo(0, 0)
    return () => { document.title = 'Friction Fixer' }
  }, [kind])
  const demoMode = mode === 'demo'
  const memberLabel = demoMode || signedIn ? 'Open workspace' : 'Sign in'
  const memberUrl = demoMode ? '/' : '/signin'
  return <div className="ff-public">
    <a className="skip-link" href="#content">Skip to content</a>
    <header className="ff-header"><nav aria-label="Main navigation" className="ff-wrap ff-nav">
      <Brand />
      <div className="ff-nav-links"><a className="ff-pricing-link" href="/welcome#pricing">Pricing</a><Link to={memberUrl}>{memberLabel}</Link>
        {mode === 'supabase' && !signedIn && <Link className="ff-nav-cta" to="/request/invitation">Request an invitation <ArrowRight size={15} /></Link>}
      </div>
    </nav></header>
    {kind ? <main id="content" className="ff-form-main">
      {mode === 'loading' ? <p role="status">Opening request form…</p> :
       mode === 'error' ? <section className="ff-form-box"><h1>Request form unavailable</h1><p>We couldn’t connect to the workspace.</p><button className="ff-primary" onClick={() => location.reload()}>Try again</button></section> :
       demoMode ? <section className="ff-form-box"><h1>Rehearsal workspace</h1><p>This copy uses synthetic Lanford Health data. You can explore it directly.</p><Link className="ff-primary" to="/">Open workspace <ArrowRight size={16}/></Link></section> :
       <RequestForm key={kind} kind={kind}/>}
    </main> : <main id="content">
      <section className="ff-hero" aria-labelledby="welcome-title">
        <SignalField />
        <div className="ff-wrap ff-hero-layout">
          <div className="ff-hero-copy">
            <h1 id="welcome-title">{product.tagline}</h1>
            <p>When a unit’s engagement score falls, compare what staff reported with what happened on shift. Choose one change to test, then see whether it helped.</p>
            <div className="ff-actions">
              {mode === 'supabase' && <Link className="ff-primary" to="/request/demo">Request a demo <ArrowRight size={17}/></Link>}
              <a href="#workflow" className="ff-secondary">See the workflow <ArrowDown size={15}/></a>
            </div>
          </div>
          <aside className="ff-case" aria-labelledby="sample-title">
            <p className="ff-case-source">Lanford Health · Synthetic case</p>
            <h2 id="sample-title">Med-Surg Night</h2>
            <dl>
              <div><dt>Staff survey</dt><dd>Nurses report less access to materials and equipment.</dd></div>
              <div><dt>Shift records</dt><dd>More medication doses ran late than expected.</dd></div>
              <div><dt>Manager’s question</dt><dd>Would changing when supplies are restocked help?</dd></div>
            </dl>
            {demoMode ? <Link to="/" className="ff-case-link">Open Lanford Health <ArrowRight size={16}/></Link> :
              sampleUrl && <a className="ff-case-link" href={sampleUrl} target="_blank" rel="noreferrer">Try the Lanford Health sample <span className="sr-only">(opens in a new tab)</span><ArrowUpRight size={16}/></a>}
          </aside>
        </div>
      </section>
      <section id="workflow" className="ff-section ff-wrap">
        <div className="ff-section-heading"><p className="ff-caption">Manager workflow</p><h2>From a score drop to a decision.</h2></div>
        <div className="ff-steps">{product.steps.map((step, i) => {
          const Icon = steps[i]
          return <article key={step.title}><Icon size={23} strokeWidth={1.5}/><h3>{step.title}</h3><p>{step.text}</p></article>
        })}</div>
      </section>
      <section id="pricing" className="ff-pricing">
        <div className="ff-section ff-wrap">
          <div className="ff-section-heading"><h2>Proposed pricing</h2><p>{product.pricing_lead}</p></div>
          <div className="ff-tiers">{product.tiers.map(t=><article key={t.name}><h3>{t.name}</h3><p className="ff-price">{t.price}</p><p>{t.period}</p>
            <ul>{t.includes.map(x=><li key={x}><Check size={14}/>{x}</li>)}</ul></article>)}</div><p className="ff-feed">{product.additional_feed}</p><p className="ff-note">{product.pricing_note}</p>
        </div>
      </section>
    </main>}
    <footer className="ff-footer"><div className="ff-wrap"><Brand onNavy /><span>Fictional hospital · Synthetic demo data</span><a href="/welcome#pricing">Pricing</a></div></footer>
  </div>
}

function RequestForm({kind}: {kind: RequestKind}) {
  const [state, setState] = useState<'ready' | 'sending' | 'done'>('ready')
  const [error, setError] = useState('')
  const heading = useRef<HTMLHeadingElement>(null)
  const title = kind === 'demo' ? 'Request a demo' : 'Request an invitation'
  useEffect(() => { if (state === 'done') heading.current?.focus() }, [state])
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (state === 'sending') return
    const fields = Object.fromEntries(new FormData(event.currentTarget))
    setError('')
    setState('sending')
    try {
      const response = await fetch('/api/access-requests', {method: 'POST', headers: {'Content-Type':'application/json'}, body:JSON.stringify({...fields, kind})})
      if (!response.ok) throw Error(response.status === 422 ? 'Check your name, email and organization.' : response.status === 429 ? 'Too many requests. Please try again later.' : 'Your request could not be saved. Please try again.')
      const receipt = await response.json().catch(()=>null)
      if (response.status !== 202 || receipt?.received !== true) throw Error('Could not confirm your request. Please try again.')
      setState('done')
    } catch (e) {
      setError(e instanceof TypeError ? 'Could not reach Friction Fixer. Check your connection and try again.' : (e as Error).message)
      setState('ready')
    }
  }
  return <section className="ff-form-box">
    <Link to="/welcome" className="ff-back"><ArrowLeft size={15}/> Back to Friction Fixer</Link>
    {state === 'done' ? <><Check className="ff-form-icon"/><h1 tabIndex={-1} ref={heading}>Request received.</h1>
      <p>{kind === 'demo' ? 'The Friction Fixer team can now review your demo request and contact you at the email you provided.' : 'A workspace administrator will review your invitation request before granting access.'}</p>
      <Link to="/welcome" className="ff-primary">Return to home <ArrowRight size={16}/></Link></> :
      <><PanelTop className="ff-form-icon"/><h1>{title}</h1>
        <p>{kind === 'demo' ? 'Walk through a nursing unit’s score drop, the evidence behind it, and the plan its manager chose.' : 'Tell us who you are so an administrator can review your request for workspace access.'}</p>
        <form onSubmit={submit}>
          <label>Your name<input name="name" required autoComplete="name" maxLength={100}/></label>
          <label>Email address<input name="email" type="email" required autoComplete="email" maxLength={254}/></label>
          <label>Organization<input name="organization" required autoComplete="organization" maxLength={160}/></label>
          {error && <p role="alert" className="ff-alert">{error}</p>}
          <button className="ff-primary" disabled={state==='sending'}>{state === 'sending' ? 'Sending…' : title}<ArrowRight size={16}/></button>
        </form></>}
  </section>
}
