import { readFileSync, readdirSync } from 'fs'
import { join, relative } from 'path'
import { parse, visit, type FragmentDefinitionNode, type SelectionSetNode } from 'graphql'

const root = join(__dirname, '../../graphql')

const gqlFiles = (directory: string): string[] =>
  readdirSync(directory, { withFileTypes: true }).flatMap((entry) =>
    entry.isDirectory()
      ? gqlFiles(join(directory, entry.name))
      : entry.name.endsWith('.gql')
        ? [join(directory, entry.name)]
        : []
  )

const documents = gqlFiles(root).map((file) => ({
  file: relative(root, file),
  document: parse(readFileSync(file, 'utf8')),
}))

const fragments = new Map<string, FragmentDefinitionNode>()
documents.forEach(({ document }) =>
  document.definitions.forEach((definition) => {
    if (definition.kind === 'FragmentDefinition') fragments.set(definition.name.value, definition)
  })
)

/** The fields one selection asks for, including through the fragments it spreads. */
const fieldNames = (selectionSet: SelectionSetNode): string[] =>
  selectionSet.selections.flatMap((selection) =>
    selection.kind === 'Field'
      ? [selection.name.value]
      : selection.kind === 'FragmentSpread'
        ? fieldNames(fragments.get(selection.name.value)!.selectionSet)
        : fieldNames(selection.selectionSet)
  )

// Apollo keeps one cache entry per Connection: a version must arrive with the hosts it names.
const REVIEWED_WITH_THE_VERSION = [
  'config',
  'hostRulesApprovedVersion',
  'hostRulesAuthoredBy',
  'hostRulesApprovedBy',
]

test('every Connection selection with a host-rules version also selects what its review shows', () => {
  const selecting: string[] = []
  const incomplete: string[] = []
  documents.forEach(({ file, document }) =>
    visit(document, {
      SelectionSet(selectionSet) {
        const names = fieldNames(selectionSet)
        if (!names.includes('hostRulesVersion')) return
        selecting.push(file)
        const missing = REVIEWED_WITH_THE_VERSION.filter((name) => !names.includes(name))
        if (missing.length) incomplete.push(`${file}: no ${missing.join(', ')}`)
      },
    })
  )

  expect(selecting).toContain('queries/agents/getAgentDetail.gql')
  expect(incomplete).toEqual([])
})
