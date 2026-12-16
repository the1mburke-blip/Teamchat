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

  function describe(agent) {
    const session = agent?.session ?? {}
    const header = session.header ?? {}
    const sid = String(session.id ?? agent?.id ?? 'unknown').replace(/^session-/, '')
    const role = String(agent?.preset ?? agent?.options?.preset ?? header.agentPreset ?? header.preset ??
      (agent?.options?.parentAgent ? 'subagent' : 'root'))
    const title = session.title ?? header.title ?? session.surface?.title
    const task = String(title ?? `dsh session ${sid.slice(0, 8)}`).slice(0, 80)
    const m = lastModel.get(agent)
    const model = m ? `${m.provider}/${m.model}` : 'unknown-model'
    return { id: 'dsh-' + sid.slice(0, 8), role, task, model }
  }

  async function start(agent) {
    if (seats.has(agent)) return
    const seat = { ...describe(agent), state: 'running' }
    const rec = { ...seat, timer: null }
    seats.set(agent, rec)
    journal({ kind: 'seat-shape', agentKeys: Object.keys(agent ?? {}).slice(0, 40), sessionKeys: Object.keys(agent?.session ?? {}).slice(0, 40), headerKeys: Object.keys(agent?.session?.header ?? {}).slice(0, 40) })
    await post({ action: 'start', ...seat })
    rec.timer = setInterval(() => {
      const cur = seats.get(agent)
      if (!cur) return
      const fresh = describe(agent) // model may resolve after the turn starts
      post({ action: 'heartbeat', id: cur.id, role: fresh.role, task: fresh.task, model: fresh.model, state: cur.state })
    }, HEARTBEAT_MS)
    rec.timer.unref?.()
  }

  async function stop(agent) {
    const rec = seats.get(agent)
    if (!rec) return
    clearInterval(rec.timer)
    seats.delete(agent)
    await post({ action: 'stop', id: rec.id })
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
          post({ action: 'heartbeat', id: rec.id, role: rec.role, task: rec.task, model: rec.model, state: rec.state })
        }
      } else {
        journal({ kind: 'request-shape', payloadKeys: Object.keys(payload ?? {}).slice(0, 30), resolvedKeys: Object.keys(resolved ?? {}).slice(0, 30) })
      }
    } catch { /* never break the request */ }
    return resolved
  })

  ctx.on('agent/status', ({ agent, status }) => {
    journal({ kind: 'status', agentId: String(agent?.id ?? ''), status })
    if (status === 'running') start(agent).catch(() => {})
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

  journal({ kind: 'activated', pid: process.pid, relayHost: new URL(relay.url).host })
}
