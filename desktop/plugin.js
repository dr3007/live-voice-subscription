import { createElement as h, useEffect, useRef, useState } from 'react'
import { host } from '@hermes/plugin-sdk'

const SURFACES = [
  { key: 'desktop', title: 'Hermes apps', hint: 'Desktop and mobile live mode' },
  { key: 'discord', title: 'Discord', hint: 'Live conversation in voice channels (/voice channel)' }
]
const title = s => (s ? s[0].toUpperCase() + s.slice(1) : '')
const card = { border: '1px solid var(--ui-border, rgba(127,127,127,.25))', borderRadius: 12, padding: 16, marginTop: 16 }
const pill = active => ({
  padding: '8px 14px', borderRadius: 999, cursor: 'pointer', marginRight: 8,
  border: '1px solid ' + (active ? 'var(--ui-accent, #4c8bf5)' : 'var(--ui-border, rgba(127,127,127,.35))'),
  background: active ? 'var(--ui-accent, #4c8bf5)' : 'transparent', color: active ? '#fff' : 'inherit'
})
const dot = ok => h('span', { 'aria-hidden': true, style: { display: 'inline-block', width: 8, height: 8, borderRadius: 4, marginRight: 6, background: ok ? '#2ea043' : ok === false ? '#d1242f' : '#9a9a9a' } })

function LiveVoiceSettings({ ctx }) {
  const [values, setValues] = useState(null)
  const [health, setHealth] = useState(null)
  const [busy, setBusy] = useState(true)
  const [testing, setTesting] = useState('')
  const [message, setMessage] = useState('')
  const [revision, setRevision] = useState(0)
  const scope = useRef(0)

  useEffect(() => {
    const refresh = () => { scope.current++; setValues(null); setHealth(null); setRevision(n => n + 1) }
    const off = [host.state.connectionId.subscribe(refresh), host.state.profile.subscribe(refresh)]
    return () => off.forEach(dispose => dispose())
  }, [])

  useEffect(() => {
    let current = true
    setBusy(true)
    setMessage('')
    ctx.rest('/providers').then(data => { if (current) setValues(data) })
      .catch(() => { if (current) setMessage('Live voice is not set up on this profile. Select the profile where Live Voice Subscription is installed.') })
      .finally(() => { if (current) setBusy(false) })
    ctx.rest('/health').then(data => { if (current) setHealth(data) }).catch(() => { if (current) setHealth({ bridge: { running: false } }) })
    return () => { current = false }
  }, [revision])

  async function choose (surface, provider, voice) {
    const current = scope.current
    setBusy(true)
    setMessage('')
    try {
      const query = voice ? `?voice=${encodeURIComponent(voice)}` : ''
      const data = await ctx.rest(`/providers/${surface}/${provider}${query}`, { method: 'PUT' })
      if (current !== scope.current) return
      setValues(data)
      const where = surface === 'all' ? 'Apps and Discord' : surface === 'desktop' ? 'Hermes apps' : 'Discord'
      const what = surface === 'discord' ? data.summary.discord : data.summary.desktop
      setMessage(`${where} will use ${what} from the next call.`)
    } catch (error) {
      if (current === scope.current) setMessage('Could not save. Reload to check the current selection.')
    } finally { if (current === scope.current) setBusy(false) }
  }

  async function test (provider) {
    setTesting(provider)
    setMessage('')
    try {
      const result = await ctx.rest(`/test/${provider}`, { method: 'POST' })
      const label = values?.providers?.[provider]?.label || title(provider)
      setMessage(result.ok
        ? `${label}: connected in ${result.session_started_s}s and stayed connected.`
        : `${label}: connection failed (${result.error || result.final_state || 'unknown'}).`)
    } catch { setMessage('The connection test could not run.') } finally { setTesting('') }
  }

  const providers = values?.providers || {}
  const bridge = health?.bridge
  const signins = health?.signins || {}

  return h('section', { style: { maxWidth: 720, padding: 24 } },
    h('h2', { style: { marginBottom: 4 } }, 'Live Voice Subscription'),
    h('p', { style: { opacity: 0.8, marginTop: 0 } }, 'Real-time voice using your ChatGPT or Grok subscription. Your agent keeps its own chat model, tools and approvals.'),

    h('div', { role: 'status', style: { ...card, display: 'flex', gap: 24, flexWrap: 'wrap' } },
      h('span', null, dot(bridge ? bridge.running : undefined), 'Voice bridge: ', bridge ? (bridge.running ? 'running' : 'not reachable') : 'checking…'),
      ...Object.entries(providers).map(([key, p]) => h('span', { key },
        dot(signins[key] ? signins[key].ok : undefined), `${p.label} sign-in: `,
        signins[key] ? (signins[key].ok ? 'ready' : 'sign in needed') : '…'))),

    ...SURFACES.map(({ key: surface, title: heading, hint }) => {
      const selected = values?.[surface]
      const voice = values?.[surface + '_voice']
      return h('div', { key: surface, style: card },
        h('div', { style: { fontWeight: 600 } }, heading),
        h('div', { style: { opacity: 0.7, fontSize: 13, marginBottom: 12 } }, hint),
        h('div', { role: 'radiogroup', 'aria-label': `${heading} provider` },
          ...Object.entries(providers).map(([key, p]) => h('button', {
            key, role: 'radio', 'aria-checked': selected === key, disabled: busy || !values,
            style: pill(selected === key), onClick: () => selected !== key && choose(surface, key)
          }, p.label))),
        selected && h('label', { style: { display: 'block', marginTop: 12 } },
          h('span', { style: { marginRight: 8 } }, 'Voice'),
          h('select', {
            'aria-label': `${heading} voice`, value: voice || '', disabled: busy,
            style: { padding: 8, borderRadius: 8, background: 'var(--ui-bg-secondary)', color: 'inherit', minWidth: 160 },
            onChange: event => choose(surface, selected, event.target.value)
          }, ...(providers[selected]?.voices || []).map(v => h('option', { key: v, value: v }, title(v))))))
    }),

    h('div', { style: { ...card, display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' } },
      h('span', { style: { marginRight: 8 } }, 'Use one provider everywhere:'),
      ...Object.entries(providers).map(([key, p]) => h('button', { key, disabled: busy, style: pill(false), onClick: () => choose('all', key) }, p.label))),

    h('div', { style: { ...card, display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' } },
      h('span', { style: { marginRight: 8 } }, 'Connection test:'),
      ...Object.entries(providers).map(([key, p]) => h('button', {
        key, disabled: !!testing || !values, style: pill(false), onClick: () => test(key)
      }, testing === key ? `Testing ${p.label}…` : `Test ${p.label}`))),

    h('p', { role: 'status', 'aria-live': 'polite', style: { marginTop: 16, minHeight: 20 } }, message),
    h('p', { style: { opacity: 0.7, fontSize: 13 } }, 'Billed to your ChatGPT or Grok subscription only — never a paid API key. Hermes\'s own voice settings show GPT-Live as "API key": that is this bridge\'s local password, not an OpenAI key, so leave it on API key. Changes apply from the next call. Chat command: /livevoice'),
    h('button', { disabled: busy, style: pill(false), onClick: () => setRevision(n => n + 1) }, 'Refresh'))
}

export default {
  id: 'live-voice-subscription', name: 'Live Voice Subscription', version: '1.3.0',
  register (ctx) {
    ctx.registerSettingsPage({ id: 'providers', title: 'Live Voice', icon: 'mic', render: () => h(LiveVoiceSettings, { ctx }) })
  }
}
