import { ParsedReference, parseAllReferences } from '@/utils/secretReferences'

// The pattern per reference type the parser used before, kept here as the reference it must match
const CROSS_APP_RE = /\$\{(?!\{)([^{}]+?)::([^{}]+?)\.([^{}]+?)\}/g
const CROSS_ENV_RE = /\$\{(?!\{)(?![^{}]*::)([^{}.]+?)\.([^{}]+?)\}/g
const LOCAL_REF_RE = /\$\{(?!\{)([^{}.]+?)\}/g

function parseByPatternPerType(value: string): ParsedReference[] {
  const refs: ParsedReference[] = []
  const consumed = new Set<string>()
  const rangeKey = (s: number, e: number) => `${s}:${e}`

  for (const m of value.matchAll(CROSS_APP_RE)) {
    const start = m.index!
    const end = start + m[0].length
    consumed.add(rangeKey(start, end))
    refs.push({
      type: 'cross-app',
      fullMatch: m[0],
      app: m[1],
      env: m[2],
      pathAndKey: m[3],
      startIndex: start,
      endIndex: end,
    })
  }

  for (const m of value.matchAll(CROSS_ENV_RE)) {
    const start = m.index!
    const end = start + m[0].length
    if (consumed.has(rangeKey(start, end))) continue
    consumed.add(rangeKey(start, end))
    refs.push({
      type: 'cross-env',
      fullMatch: m[0],
      env: m[1],
      pathAndKey: m[2],
      startIndex: start,
      endIndex: end,
    })
  }

  for (const m of value.matchAll(LOCAL_REF_RE)) {
    const start = m.index!
    const end = start + m[0].length
    if (consumed.has(rangeKey(start, end))) continue
    refs.push({
      type: 'local',
      fullMatch: m[0],
      pathAndKey: m[1],
      startIndex: start,
      endIndex: end,
    })
  }

  return refs.sort((a, b) => a.startIndex - b.startIndex)
}

const ORDINARY_VALUES = [
  '',
  'plain value',
  '${DB_HOST}',
  'prefix ${DB_HOST} suffix',
  '${backend/API_KEY}',
  '${/backend/config/LOG_LEVEL}',
  '${staging.DB_HOST}',
  '${staging.backend/API_KEY}',
  '${staging./KEY}',
  '${OtherApp::production.SECRET}',
  '${OtherApp::production.backend/SECRET}',
  '${my.app::prod.KEY}',
  '${my app::Production.KEY}',
  '${app::env.a.b.c}',
  'postgres://${DB_USER}:${DB_PASS}@${DB_HOST}:5432/${DB_NAME}',
  '{"url": "${staging.API_URL}", "key": "${OtherApp::production.backend/KEY}"}',
  '${DEBUG}-${Production.DEBUG}',
  '${LOCAL}-${OtherApp::production.SECRET}',
  '${L2}|${prod.DB}|${app::prod.KEY}',
  '${A}${B}${C}',
  '${a::b.c}${d.e}${f}',
  '${{RAILWAY_VAR}}',
  '${{ shared.RAILWAY }} ${DB_HOST}',
  '${{A}} ${b.c} ${{d::e.f}}',
]

const UNUSUAL_VALUES = [
  '${}',
  '${ }',
  '${',
  '}',
  '${A',
  'A}',
  '$${A}',
  '${${A}}',
  '${A}}',
  '{${A}}',
  '${.}',
  '${.a}',
  '${a.}',
  '${a..b}',
  '${a.b.c}',
  '${a.:}',
  '${a.::}',
  '${::}',
  '${:::.}',
  '${::a.b}',
  '${:a.b}',
  '${a:b.c}',
  '${a::}',
  '${a::b}',
  '${a::.b}',
  '${a::b.}',
  '${a:::b.c}',
  '${a::::.b}',
  '${::::a.b}',
  '${a::b::c.d}',
  '${a::b.c::d.e}',
  '${env.a::b}',
  '${a.b::c.d}',
  '${\n}',
  '${a\nb.c}',
  '${a b::c d.e f}',
  '${ключ}',
  '${😀.x}',
  '${a::😀.x}',
]

// Random values from a few pieces, with a fixed seed so a failure can be replayed
function generatedValues(count: number): string[] {
  const pieces = ['${', '$', '{', '}', ':', '::', '.', 'a', 'B', '/', ' ', '\n', '"']
  let state = 7
  const next = () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0
    return state / 2 ** 32
  }
  const values: string[] = []
  for (let i = 0; i < count; i++) {
    const length = 1 + Math.floor(next() * 12)
    let value = ''
    for (let j = 0; j < length; j++) value += pieces[Math.floor(next() * pieces.length)]
    values.push(value)
  }
  return values
}

describe('parseAllReferences', () => {
  test('finds the same references as a pattern per reference type', () => {
    const types = new Set<string>()
    for (const value of [...ORDINARY_VALUES, ...UNUSUAL_VALUES, ...generatedValues(20000)]) {
      const refs = parseAllReferences(value)
      expect({ value, refs }).toStrictEqual({ value, refs: parseByPatternPerType(value) })
      refs.forEach((ref) => types.add(ref.type))
    }
    expect(Array.from(types).sort()).toEqual(['cross-app', 'cross-env', 'local'])
  })

  test('parses a long run of colons and dots in well under a second', () => {
    const values = [
      '${' + ':'.repeat(2000) + '.'.repeat(2000),
      '${' + ':'.repeat(2000) + '.'.repeat(2000) + '{',
      '${a' + '::.'.repeat(1333),
    ]
    for (const value of values) {
      const started = performance.now()
      const refs = parseAllReferences(value)
      expect(performance.now() - started).toBeLessThan(100)
      expect(refs).toEqual([])
    }
  })
})
