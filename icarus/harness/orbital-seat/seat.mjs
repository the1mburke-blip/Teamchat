// icarus-orbital-seat: report each live dsh agent (seat) to the Orbital UI relay (NOT-99).
// running -> POST start, then heartbeat every 15 s; idle/disposed -> POST stop.
// Seat fields come only from the harness: agent id, preset, real resolved provider/model, session title.
// Key: ~/.orbital_relay.json, read in-process, never logged. Journal holds ids, states, HTTP results only.
// No model calls, no tools, no permission changes. Rollback: remove the icarus-orbital-seat row in cordis.patch.yml.
import { readFileSync, appendFileSync, mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { homedir } from 'node:os'
import { randomUUID } from 'node:crypto'

export const name = 'icarus-orbital-seat'
// rev 5 control plane needs the agent factory (same service icarus-supervisor uses).
export const inject = ['agents']

const HEARTBEAT_MS = 15000

export function apply(ctx, config = {}) {
  if (config.enabled === false) return
  const journalDir = config.journalDir ?? join(homedir(), '.dsh', 'icarus-learning')
  const journal = (rec) => {
    try {
      mkdirSync(journalDir, { recursive: true })
      appendFileSync(join(journalDir, 'orbital-seat.jsonl'), JSON.stringify({ at: new Date().toISOString(), ...rec }) + '\n')
    } catch { /* observers must not throw */ }
  }
  let relay
  try {
    const cfg = JSON.parse(readFileSync(join(homedir(), '.orbital_relay.json'), 'utf8').replace(/^﻿/, ''))
    if (!cfg.url || !cfg.key) throw new Error('missing url/key')
    relay = { url: cfg.url, key: cfg.key }
  } catch (error) {
    journal({ kind: 'disabled', reason: 'relay config unavailable: ' + (error.code ?? error.message) })
    return
  }

  const seats = new Map() // agent -> { id, role, task, model, timer, started }
  const lastModel = new WeakMap()
  const controlLabel = new WeakMap() // agents created for a UI directive -> seat task text

  async function post(payload) {
    const t = new Date().toISOString()
    try {
      const res = await fetch(relay.url, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ ...payload, key: relay.key }),
        signal: AbortSignal.timeout(30000),
      })
      const text = (await res.text()).split(relay.key).join('<redacted>')
      let ok = false
      try { ok = JSON.parse(text).ok === true } catch {}
      journal({ kind: 'post', t, request_body: { ...payload, key: '<redacted>' }, http: res.status, ok, response_raw: text.slice(0, 2000) })
      return ok
    } catch (error) {
      journal({ kind: 'post', t, request_body: { ...payload, key: '<redacted>' }, ok: false, error: String(error.name ?? error) })
      return false
    }
  }

  // Title as the harness stores it (projcache): sub-agents use rows.subagent.val.identity.label
  // (the label their parent gave them), sessions use rows.title. null when not written yet.
  function sessionTitle(fullId, sub) {
    try {
      const file = join(homedir(), '.dsh', 'storages', 'session_projcache', 'sessions', `${fullId}.json`)
      const rows = JSON.parse(readFileSync(file, 'utf8'))?.record?.rows ?? {}
      const label = sub ? rows.subagent?.val?.identity?.label : null
      const val = (typeof label === 'string' && label.trim()) ? label : rows.title?.val
      return typeof val === 'string' && val.trim() ? val.trim() : null
    } catch { return null }
  }

  // Observed: top-level dsh agents have ids "session-<uuid>"; sub-agents have bare uuids.
  function isSubagent(agent) {
    return !String(agent?.id ?? '').startsWith('session-')
  }

  function describe(agent) {
    const session = agent?.session ?? {}
    const header = session.header ?? {}
    const fullId = String(agent?.id ?? session.id ?? 'unknown')
    const sid = fullId.replace(/^session-/, '')
    const sub = isSubagent(agent)
    const preset = agent?.preset ?? agent?.options?.preset ?? header.agentPreset ?? header.preset
    const role = sub ? `subagent${preset ? ' (' + preset + ')' : ''}` : String(preset ?? 'root')
    const opt = agent?.options ?? {}
    const subTask = [opt.title, opt.description, opt.name, opt.task].find((v) => typeof v === 'string' && v.trim())
    const title = sub ? (subTask ?? sessionTitle(fullId, true)) : (sessionTitle(fullId, false) ?? session.title ?? header.title)
    const task = String(controlLabel.get(agent) ?? title ?? (sub ? `sub-agent ${sid.slice(0, 8)}` : `dsh session ${sid.slice(0, 8)}`)).slice(0, 80)
    const m = lastModel.get(agent)
    const model = m ? `${m.provider}/${m.model}` : 'unknown-model'
    return { id: 'dsh-' + sid.slice(0, 8), role, task, model }
  }

  // All posts for one seat go through its queue, so start always reaches the relay first.
  function send(rec, payload) {
    rec.queue = rec.queue.then(() => post(payload), () => post(payload))
    return rec.queue
  }

  // Pilot (sun) = the most recent top-level session. The relay's pilot has only status + lastPrompt,
  // so lastPrompt carries "<session title> · <provider/model>" (never the user's prompt text).
  const pilot = { agent: null, label: '', status: '', queue: Promise.resolve() }
  // beat=true re-sends an unchanged running pilot so the relay's pilot TTL sees it alive.
  function sendPilot(status, rec, beat = false) {
    const label = rec ? `${rec.task} · ${rec.model}` : pilot.label
    const changed = status !== pilot.status || label !== pilot.label
    if (!changed && !beat) return
    pilot.status = status
    pilot.label = label
    const body = changed ? { action: 'pilot', status, lastPrompt: label } : { action: 'pilot', status, lastPrompt: label, beat: true }
    pilot.queue = pilot.queue.then(() => post(body), () => post(body))
  }

  function start(agent) {
    if (seats.has(agent)) return
    const seat = { ...describe(agent), state: 'running' }
    const rec = { ...seat, timer: null, queue: Promise.resolve() }
    seats.set(agent, rec)
    journal({ kind: 'seat-shape', sub: isSubagent(agent), agentKeys: Object.keys(agent ?? {}).slice(0, 40), optionKeys: Object.keys(agent?.options ?? {}).slice(0, 40), headerKeys: Object.keys(agent?.session?.header ?? {}).slice(0, 40) })
    send(rec, { action: 'start', ...seat })
    if (!isSubagent(agent)) { pilot.agent = agent; sendPilot('running', rec) }
    rec.timer = setInterval(() => {
      const cur = seats.get(agent)
      if (!cur) return
      const fresh = describe(agent) // model may resolve after the turn starts
      Object.assign(cur, { role: fresh.role, task: fresh.task, model: fresh.model })
      send(cur, { action: 'heartbeat', id: cur.id, role: cur.role, task: cur.task, model: cur.model, state: cur.state })
      if (pilot.agent === agent) sendPilot('running', cur, true)
    }, HEARTBEAT_MS)
    rec.timer.unref?.()
  }

  function stop(agent) {
    const rec = seats.get(agent)
    if (!rec) return Promise.resolve()
    clearInterval(rec.timer)
    seats.delete(agent)
    if (pilot.agent === agent) { pilot.agent = null; sendPilot('idle', rec) }
    return send(rec, { action: 'stop', id: rec.id })
  }

  ctx.on('agent/request', async (payload, next) => {
    const resolved = await next()
    try {
      const agent = payload?.agent
      const route = resolved?.provider && resolved?.model ? resolved : (payload?.provider && payload?.model ? payload : null)
      if (agent && route) {
        lastModel.set(agent, { provider: route.provider, model: route.model })
        const rec = seats.get(agent)
        if (rec && rec.model === 'unknown-model') {
          rec.model = `${route.provider}/${route.model}`
          send(rec, { action: 'heartbeat', id: rec.id, role: rec.role, task: rec.task, model: rec.model, state: rec.state })
          if (pilot.agent === agent) sendPilot('running', rec)
        }
      } else {
        journal({ kind: 'request-shape', payloadKeys: Object.keys(payload ?? {}).slice(0, 30), resolvedKeys: Object.keys(resolved ?? {}).slice(0, 30) })
      }
    } catch { /* never break the request */ }
    return resolved
  })

  ctx.on('agent/status', ({ agent, status }) => {
    journal({ kind: 'status', agentId: String(agent?.id ?? ''), status })
    if (status === 'running') start(agent)
    else if (status === 'idle') stop(agent).catch(() => {})
  })

  ctx.on('agent/error', ({ agent }) => {
    const rec = seats.get(agent)
    if (rec) rec.state = 'failed'
  })

  ctx.on('agent/disposed', (agent) => {
    const a = agent?.agent ?? agent
    stop(a).catch(() => {})
  })

  // ---- Control plane (rev 5): UI directive -> relay queue -> this harness -> progress/result back. ----
  // Pilot directives run in one dedicated root session ("Orbital pilot"); sub-agent directives run in a new
  // child agent of that session, on the model the UI chose. Nothing here changes permissions or tools: the
  // agents get the harness's normal tools and gates (icarus-gate still applies).
  const control = config.control ?? {}
  const POLL_MS = control.pollMs ?? 5000
  const pilotModel = control.pilotModel ?? 'google/gemini-3.1-flash-lite'
  const subagentModel = control.subagentModel ?? 'openrouter/nvidia/nemotron-3.5-lightning:free'
  const cwd = control.cwd ?? process.cwd()
  const tasks = new Map() // task id -> { id, agent, text, chunks, lastPost, state }
  let orbitalPilot = null

  const route = (m) => { const s = String(m); const i = s.indexOf('/'); return i > 0 ? { provider: s.slice(0, i), model: s.slice(i + 1) } : null }
  // One ordered chain per task, so a late progress post can never overwrite the final state.
  const reportChains = new Map()
  const report = (id, fields) => {
    const prev = reportChains.get(id) ?? Promise.resolve()
    const next = prev.then(() => post({ action: 'task', id, ...fields }), () => post({ action: 'task', id, ...fields }))
    reportChains.set(id, next)
    if (['done', 'failed', 'cancelled', 'blocked'].includes(fields.state)) next.finally(() => { if (reportChains.get(id) === next) reportChains.delete(id) })
    return next
  }

  async function makeAgent(model, parentAgent) {
    if (typeof ctx.agents?.create !== 'function') throw new Error('ctx.agents.create unavailable in this harness build')
    const r = route(model)
    if (!r) throw new Error(`model "${model}" is not provider/model`)
    const handle = await ctx.agents.create({
      sessionId: (parentAgent ? '' : 'session-') + 'orb' + randomUUID().replaceAll('-', '').slice(0, 13),
      meta: { cwd },
      agentOptions: { provider: r.provider, model: r.model },
      ...(parentAgent ? { parentAgent } : {}),
    })
    return handle.agent
  }

  async function pilotAgent(model) {
    const want = model || pilotModel
    if (orbitalPilot && ctx.agents.get(orbitalPilot.agent.id) === orbitalPilot.agent && orbitalPilot.model === want) return orbitalPilot.agent
    orbitalPilot = { agent: await makeAgent(want, null), model: want }
    journal({ kind: 'control-pilot', agentId: orbitalPilot.agent.id, model: want })
    return orbitalPilot.agent
  }

  async function run(d) {
    const sub = d.target === 'subagent'
    const model = d.model || (sub ? subagentModel : pilotModel)
    const task = { id: d.id, text: d.text, chunks: [], tools: 0, lastPost: 0, state: 'running', agent: null, model }
    tasks.set(d.id, task)
    try {
      const parent = sub ? await pilotAgent(null) : null
      const agent = sub ? await makeAgent(model, parent) : await pilotAgent(model)
      task.agent = agent
      controlLabel.set(agent, (sub ? 'UI sub-agent: ' : 'UI pilot: ') + d.text.replace(/\s+/g, ' ').slice(0, 60))
      const label = sub ? `subagent ${String(agent.id).slice(0, 8)}` : `orbital pilot ${String(agent.id).replace(/^session-/, '').slice(0, 8)}`
      await report(d.id, { state: 'running', model, agent: label, progress: 'prompt queued in harness ' + new Date().toISOString() })
      const message = deepFreeze({ id: randomUUID(), role: 'user', content: [{ type: 'text', text: d.text }], source: { kind: 'user' } })
      agent.followup(message)
    } catch (error) {
      task.state = 'failed'
      tasks.delete(d.id)
      await report(d.id, { state: 'failed', error: String(error?.message ?? error).slice(0, 300) })
    }
  }

  function taskFor(session) {
    for (const t of tasks.values()) if (t.agent && t.agent.session === session) return t
    return null
  }

  ctx.on('session/event', (session, event) => {
    const t = taskFor(session)
    if (!t) return
    try {
      const now = Date.now()
      if (event.type === 'turn/start') report(t.id, { state: 'running', progress: `turn ${event.data?.turn} started` })
      else if (event.type === 'tool/call') {
        t.tools += 1
        if (now - t.lastPost > 3000) { t.lastPost = now; report(t.id, { progress: `tool call ${t.tools}: ${String(event.data?.name ?? event.data?.call?.name ?? 'tool').slice(0, 60)}` }) }
      } else if (event.type === 'assistant/message') {
        for (const b of event.data?.message?.content ?? []) if (b?.type === 'text' && b.text) t.chunks.push(b.text)
        if (now - t.lastPost > 3000) { t.lastPost = now; report(t.id, { progress: `answer streaming (${t.chunks.join('').length} chars)` }) }
      } else if (event.type === 'turn/end') {
        const reason = event.data?.reason ?? {}
        const kind = reason.kind ?? 'unknown'
        const state = kind === 'aborted' ? 'cancelled' : kind === 'error' ? 'failed' : kind === 'blocked' ? 'blocked' : 'done'
        const result = t.chunks.join('\n').trim()
        tasks.delete(t.id)
        report(t.id, {
          state,
          progress: `turn ended: ${kind}${t.tools ? `, ${t.tools} tool calls` : ''}`,
          result: result || (state === 'done' ? '(the model returned no text)' : ''),
          ...(kind === 'error' ? { error: String(reason.error?.message ?? 'error').slice(0, 300) } : {}),
          ...(kind === 'blocked' ? { error: 'turn blocked by a harness gate before the model ran' } : {}),
        })
      }
    } catch { /* never break the session */ }
  })

  async function poll() {
    let res
    try {
      const r = await fetch(relay.url, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ action: 'take', key: relay.key }), signal: AbortSignal.timeout(30000) })
      res = JSON.parse(await r.text())
    } catch (error) { return }
    if (!res?.ok) return
    if (res.directives?.length || res.cancels?.length) journal({ kind: 'take', at: res.takenAt, directives: (res.directives ?? []).map((d) => ({ id: d.id, target: d.target, model: d.model, chars: String(d.text).length })), cancels: res.cancels })
    for (const c of res.cancels ?? []) {
      const t = tasks.get(c.id)
      if (t?.agent) { try { t.agent.cancel({ kind: 'user' }); report(c.id, { progress: 'cancel sent to harness ' + new Date().toISOString() }) } catch (e) { report(c.id, { error: 'cancel failed: ' + String(e?.message ?? e) }) } }
      else report(c.id, { state: 'cancelled', progress: 'not running in this harness when the cancel arrived' })
    }
    for (const d of res.directives ?? []) run(d)
  }
  const pollTimer = setInterval(() => { poll().catch(() => {}) }, POLL_MS)
  pollTimer.unref?.()

  ctx.effect?.(() => () => {
    clearInterval(pollTimer)
    for (const agent of [...seats.keys()]) stop(agent).catch(() => {})
  })

  journal({ kind: 'activated', rev: 6, pid: process.pid, relayHost: new URL(relay.url).host, control: { pollMs: POLL_MS, pilotModel, subagentModel, agentsService: typeof ctx.agents?.create === 'function' } })
}

function deepFreeze(o) { if (o && typeof o === 'object') { Object.values(o).forEach(deepFreeze); Object.freeze(o) } return o }
