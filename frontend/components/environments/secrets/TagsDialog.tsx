import { EnvironmentType, SecretTagType } from '@/apollo/graphql'
import { useLazyQuery, useMutation } from '@apollo/client'
import clsx from 'clsx'
import { useContext, useState, useRef } from 'react'
import { FaCheckSquare, FaSquare, FaTags, FaPlus, FaPalette } from 'react-icons/fa'
import { FaCircle } from 'react-icons/fa6'
import { Tag } from '../Tag'
import { GetSecretTags } from '@/graphql/queries/secrets/getSecretTags.gql'
import { CreateNewSecretTag } from '@/graphql/mutations/environments/createSecretTag.gql'
import { Button, ButtonSize } from '../../common/Button'
import GenericDialog from '@/components/common/GenericDialog'
import { organisationContext } from '@/contexts/organisationContext'
import { EnvChip, EnvLabel } from './EnvLabel'
import { LabelFrom, iconBoxClass, labelClass } from './menuLabels'
import { areTagsAreSame } from '@/utils/tags'
import { envScope, generateRandomHexColor, keptOwn, listNames } from '@/utils/copy'
import { tagsAcross } from '@/utils/appSecrets'

const TagCreator = (props: { orgId: string }) => {
  const { orgId } = props

  const colorInputRef = useRef<HTMLInputElement>(null)

  const handleTriggerClick = () => {
    colorInputRef.current?.click()
  }

  const [createSecretTag] = useMutation(CreateNewSecretTag)

  const [newTag, setNewTag] = useState<Partial<SecretTagType>>({
    name: '',
    color: generateRandomHexColor(),
  })

  const handleNewTagNameChange = (name: string) => setNewTag({ ...newTag, ...{ name } })

  const handleNewTagColorChange = (color: string) => setNewTag({ ...newTag, ...{ color } })

  const handleCreateTag = async () => {
    const { name, color } = newTag

    if (!name) return false

    await createSecretTag({
      variables: {
        orgId,
        name,
        color,
      },
      refetchQueries: [
        {
          query: GetSecretTags,
          variables: {
            orgId,
          },
        },
      ],
    })
    setNewTag({ name: '', color: generateRandomHexColor() })
  }

  return (
    <div className="space-y-2">
      <div className="text-xs font-medium text-black dark:text-white">Create a new tag</div>
      <div className="flex items-center w-full justify-between ">
        <div className="flex items-center gap-2 bg-zinc-200 dark:bg-zinc-800 rounded-full px-2">
          <button
            className="h-6 w-6 rounded-full flex items-center justify-center"
            style={{ backgroundColor: `${newTag.color}` }}
            onClick={handleTriggerClick}
          >
            <FaPalette className="text-sm" />
          </button>
          <input
            className="text-xs text-black dark:text-white custom rounded-full bg-zinc-200 dark:bg-zinc-800"
            placeholder="Tag name"
            value={newTag.name}
            onChange={(e) => handleNewTagNameChange(e.target.value)}
          />
          <input
            type="color"
            ref={colorInputRef}
            value={newTag.color}
            onChange={(e) => handleNewTagColorChange(e.target.value)}
            className="hidden"
          />
        </div>
        <Button
          variant={newTag.name!.length === 0 ? 'secondary' : 'primary'}
          disabled={newTag.name!.length === 0}
          onClick={handleCreateTag}
        >
          <FaPlus />
          Create new tag
        </Button>
      </div>
    </div>
  )
}

/** One env's tags on a secret */
export type EnvTags = { env: Partial<EnvironmentType>; tags: SecretTagType[] }

/**
 * A secret's tags in one env, or in several. Each env has its own: where they agree one checklist
 * edits them all. Where they differ each tag shows, read-only, with the envs that have it, and one
 * set can replace them all, starting from the tags every env has
 */
export const TagsDialog = (props: {
  secretName: string
  values: EnvTags[]
  /** The envs whose tags changed, each with its new tags */
  onChange: (byEnv: Record<string, SecretTagType[]>) => void
  disabled?: boolean
  /** Envs holding the secret that aren't among `values`: they keep their tags */
  keptEnvNames?: string[]
  /** Breakpoint from which the button shows its text label */
  labelFrom?: LabelFrom
  size?: ButtonSize
}) => {
  const {
    secretName,
    values,
    onChange,
    disabled,
    keptEnvNames = [],
    labelFrom = '2xl',
    size,
  } = props

  const { activeOrganisation: organisation } = useContext(organisationContext)
  const orgId = organisation?.id

  const dialogRef = useRef<{ openModal: () => void; closeModal: () => void }>(null)

  const [getOrgTags, { data: orgTags }] = useLazyQuery(GetSecretTags)

  const single = values.length === 1
  const across = tagsAcross(values.map(({ env, tags }) => ({ envId: env.id!, tags })))
  const onEvery = across.filter(({ envIds }) => envIds.length === values.length)
  const agree = onEvery.length === across.length
  const untagged = values.filter(({ tags }) => tags.length === 0)
  const namesOf = (envIds: string[]) =>
    listNames(values.filter(({ env }) => envIds.includes(env.id!)).map(({ env }) => env.name!))

  // Taken from the values each time the dialog opens: they may have changed since it last did
  const [mode, setMode] = useState<'edit' | 'summary' | 'replace'>('edit')
  const [picked, setPicked] = useState<SecretTagType[]>([])

  // Where they differ, one set for all starts from the tags every env has
  const startingTags = () => onEvery.map(({ tag }) => tag)

  const handleOpen = () => {
    getOrgTags({ variables: { orgId } })
    setMode(agree ? 'edit' : 'summary')
    setPicked(startingTags())
  }

  const togglePicked = (tag: SecretTagType) =>
    setPicked((prev) =>
      prev.some(({ id }) => id === tag.id) ? prev.filter(({ id }) => id !== tag.id) : [...prev, tag]
    )

  const applyPicked = () => {
    const changed: Record<string, SecretTagType[]> = {}
    for (const { env, tags } of values) {
      if (!areTagsAreSame(tags, picked)) changed[env.id!] = picked
    }
    if (Object.keys(changed).length > 0) onChange(changed)
  }

  // Tags that agree apply as the dialog closes; replacing tags that differ takes Save
  const handleClose = () => {
    if (mode === 'edit') applyPicked()
  }

  const handleSave = () => {
    applyPicked()
    dialogRef.current?.closeModal()
  }

  const handleCancel = () => {
    setMode('summary')
    setPicked(startingTags())
  }

  if (!orgId) return null

  const scope = envScope(
    values.map(({ env }) => env.name!),
    keptEnvNames.length > 0
  )
  const kept = keptOwn(keptEnvNames)

  const chips = (of: EnvTags[]) => of.map(({ env }) => <EnvChip key={env.id} env={env} />)

  // Every env, all but a few of many, or the few
  const holdersOf = (envIds: string[]) => {
    if (envIds.length === values.length) {
      return (
        <span className="text-2xs text-neutral-500">
          Every environment{keptEnvNames.length > 0 && ' shown'}
        </span>
      )
    }
    const missing = values.filter(({ env }) => !envIds.includes(env.id!))
    if (values.length > 4 && missing.length < envIds.length) {
      return (
        <>
          <span className="text-3xs text-neutral-500">All but</span>
          {chips(missing)}
        </>
      )
    }
    return chips(values.filter(({ env }) => envIds.includes(env.id!)))
  }

  return (
    <GenericDialog
      ref={dialogRef}
      title={`Update ${secretName} tags`}
      dialogTitle={
        <div className="min-w-0 space-y-1">
          <h3 className="text-sm font-medium leading-6 text-zinc-800 dark:text-zinc-200">
            Update <span className="font-mono ph-no-capture break-all">{secretName}</span> tags
          </h3>
          {single && <EnvLabel env={values[0].env} className="text-xs text-neutral-500" />}
        </div>
      }
      buttonVariant="menu"
      buttonContent={
        <>
          <span className={iconBoxClass(size)}>
            <FaTags />
          </span>{' '}
          {across.length > 0 && (
            <span
              className="flex items-center gap-0.5"
              // A tag only some envs have names them
              title={across
                .map(({ tag, envIds }) =>
                  envIds.length === values.length ? tag.name : `${tag.name} (${namesOf(envIds)})`
                )
                .join(', ')}
            >
              {across
                .slice(0, 4)
                .map(({ tag, envIds }) =>
                  envIds.length === values.length ? (
                    <FaCircle key={tag.id} className="text-[7px]" style={{ color: tag.color }} />
                  ) : (
                    <FaCircle
                      key={tag.id}
                      className="text-[7px] opacity-40"
                      style={{ color: tag.color }}
                    />
                  )
                )}
              {across.length > 4 && <span className="text-3xs">+{across.length - 4}</span>}
            </span>
          )}
          <span className={labelClass(labelFrom, size)}>Tags</span>
        </>
      }
      buttonProps={{ tabIndex: -1, disabled, size }}
      onOpen={handleOpen}
      onClose={handleClose}
    >
      <div className="space-y-4 pt-4">
        {mode === 'summary' ? (
          <>
            <p className="text-xs text-neutral-500">
              Each environment{keptEnvNames.length > 0 && ' shown'} has its own tags.
            </p>
            <div className="rounded-lg ring-1 ring-inset ring-neutral-500/20">
              <table className="w-full text-left">
                <tbody className="divide-y divide-neutral-500/20">
                  {across.map(({ tag, envIds }) => (
                    <tr key={tag.id}>
                      <td className="w-px whitespace-nowrap py-2 pl-3 pr-3">
                        <span className="block w-fit">
                          <Tag tag={tag} />
                        </span>
                      </td>
                      <td className="py-2 pr-3">
                        <div className="flex flex-wrap items-center gap-1">{holdersOf(envIds)}</div>
                      </td>
                    </tr>
                  ))}
                  {untagged.length > 0 && (
                    <tr>
                      <td className="w-px whitespace-nowrap py-2 pl-3 pr-3 text-2xs italic text-neutral-500">
                        No tags
                      </td>
                      <td className="py-2 pr-3">
                        <div className="flex flex-wrap items-center gap-1">{chips(untagged)}</div>
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
            <p className="text-xs text-neutral-500">
              To change one environment&apos;s tags, use its value&apos;s menu.
            </p>
            <div className="flex justify-end gap-2">
              <Button variant="secondary" onClick={() => setMode('replace')}>
                Set the same tags for all
              </Button>
              <Button variant="primary" onClick={() => dialogRef.current?.closeModal()}>
                Done
              </Button>
            </div>
          </>
        ) : (
          <>
            <div className="grid grid-cols-2 sm:grid-cols-4">
              {orgTags?.secretTags.map((tag: SecretTagType) => {
                const isPicked = picked.some(({ id }) => id === tag.id)
                return (
                  <button
                    key={tag.id}
                    type="button"
                    role="checkbox"
                    aria-checked={isPicked}
                    onClick={() => togglePicked(tag)}
                    className="flex min-w-0 items-center gap-2 rounded-md p-2 text-left transition-colors ease hover:bg-zinc-200 dark:hover:bg-zinc-600"
                  >
                    <span className="flex shrink-0 items-center">
                      {isPicked ? (
                        <FaCheckSquare className="text-emerald-500" />
                      ) : (
                        <FaSquare className="text-zinc-300 dark:text-zinc-700" />
                      )}
                    </span>
                    <span
                      className={clsx(
                        'w-fit transition-opacity ease',
                        isPicked ? 'opacity-100' : 'opacity-70'
                      )}
                    >
                      <Tag tag={tag} />
                    </span>
                  </button>
                )
              })}
            </div>
            {!single && (
              <p className="text-xs text-neutral-500">
                {mode === 'edit' ? `Applies to ${scope}.` : `Replaces the tags in ${scope}.`}
                {kept && ` ${kept}`}
              </p>
            )}
            <div className="flex justify-end gap-2">
              {mode === 'replace' && (
                <Button variant="secondary" onClick={handleCancel}>
                  Cancel
                </Button>
              )}
              <Button
                variant="primary"
                onClick={mode === 'replace' ? handleSave : () => dialogRef.current?.closeModal()}
              >
                {mode === 'replace' ? 'Save' : 'Done'}
              </Button>
            </div>
            <div className="border-t border-neutral-500/40 pt-4">
              <TagCreator orgId={orgId} />
            </div>
          </>
        )}
      </div>
    </GenericDialog>
  )
}
