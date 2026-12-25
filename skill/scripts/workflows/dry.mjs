// Runs the scripts beside it with stand-ins for the hooks of the Workflow tool: no agent starts. For test_workflows.py.
//   echo '[{"script": "record-walk.js", "args": {...}, "answers": {"LABEL": {...} or null}, "slow": ["LABEL"]}]' | node dry.mjs
// An agent whose label is in slow answers long after the others.
// An agent answers with the smallest thing that its schema allows, and with what answers has for its label over that.
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'

const here = new URL('.', import.meta.url)
const Script = Object.getPrototypeOf(async () => {}).constructor
const least = s => s.enum ? s.enum[0] : s.type === 'object' ? Object.fromEntries(s.required.map(k => [k, least(s.properties[k])])) : s.type === 'array' ? [] : s.type === 'integer' ? s.minimum ?? 1 : 'x'

function read(name) {
  const [, literal, body] = /^export const meta = (\{\n[^]*?\n\})\n([^]*)$/.exec(readFileSync(new URL(name, here), 'utf8'))
  const bare = literal.replace(/'[^'\n]*'/g, '0')
  if (!/^(?:[{}[\],\s0]|\w+:)*$/.test(bare)) throw new Error(`${name}: meta is no plain literal`)
  // process and the like are not there in a workflow; Date and Math.random would break its resuming.
  const run = new Script('agent', 'parallel', 'phase', 'log', 'args', 'workflow', 'process', 'require', 'Date', body)
  return { meta: runInNewContext(`(${literal})`), run }
}

async function dry({ script, args, answers = {}, slow = [] }) {
  const calls = [], logs = [], phases = [], working = new Set(), nested = []
  const hooks = (args, depth) => [
    async (prompt, { label, phase, schema }) => {
      const call = { label, phase, prompt, beside: [...working], depth }
      calls.push(call)
      for (const w of working) calls.findLast(c => c.label === w).beside.push(label)
      working.add(label)
      for (let turn = slow.includes(label) ? 20 : 1; turn; turn--) await new Promise(setImmediate)
      working.delete(label)
      return answers[label] === null ? null : { ...least(schema), ...answers[label] }
    },
    jobs => Promise.all(jobs.map(async job => { try { return await job() } catch { return null } })),
    title => phases.push(title),
    line => logs.push(line),
    args,
    async ({ scriptPath }, inner) => {
      const folder = `${args.skill}/scripts/workflows/`
      if (depth || !scriptPath.startsWith(folder)) throw new Error(`cannot run ${scriptPath}`)
      nested.push({ script: scriptPath.slice(folder.length), args: inner })
      return read(scriptPath.slice(folder.length)).run(...hooks(inner, depth + 1))
    },
  ]
  const { meta, run } = read(script)
  try {
    return { meta, calls, logs, phases, nested, result: await run(...hooks(args, 0)) }
  } catch (e) {
    return { meta, calls, logs, phases, nested, error: e.message }
  }
}

const jobs = JSON.parse(readFileSync(0, 'utf8')), out = []
for (const job of jobs) out.push(await dry(job))
console.log(JSON.stringify(out))
