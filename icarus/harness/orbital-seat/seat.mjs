// icarus-orbital-seat: report each live dsh agent (seat) to the Orbital UI relay (NOT-99).
// running -> POST start, then heartbeat every 15 s; idle/disposed -> POST stop.
// Seat fields come only from the harness: agent id, preset, real resolved provider/model, session title.
// Key: ~/.orbital_relay.json, read in-process, never logged. Journal holds ids, states, HTTP results only.
// No model calls, no tools, no permission changes. Rollback: remove the icarus-orbital-seat row in cordis.patch.yml.
import { readFileSync, appendFileSync, mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { homedir } from 'node:os'

export const name = 'icarus-orbital-seat'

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
    const task = String(title ?? (sub ? `sub-agent ${sid.slice(0, 8)}` : `dsh session ${sid.slice(0, 8)}`)).slice(0, 80)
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

  ctx.effect?.(() => () => {
    for (const agent of [...seats.keys()]) stop(agent).catch(() => {})
  })

  journal({ kind: 'activated', rev: 4, pid: process.pid, relayHost: new URL(relay.url).host })
}
