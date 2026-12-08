import { EnvironmentType, SecretTagType } from '@/apollo/graphql'
import { useLazyQuery, useMutation } from '@apollo/client'
import clsx from 'clsx'
import { ReactNode, useContext, useState, useRef } from 'react'
import { FaCheckSquare, FaMinusSquare, FaSquare, FaTags, FaPlus, FaPalette } from 'react-icons/fa'
import { FaCircle, FaRegCircle } from 'react-icons/fa6'
import { Tag } from '../Tag'
import { GetSecretTags } from '@/graphql/queries/secrets/getSecretTags.gql'
import { CreateNewSecretTag } from '@/graphql/mutations/environments/createSecretTag.gql'
import { Button, ButtonSize } from '../../common/Button'
import GenericDialog from '@/components/common/GenericDialog'
import { organisationContext } from '@/contexts/organisationContext'
import { EnvLabel } from './EnvLabel'
import { LabelFrom, iconBoxClass, labelClass } from './menuLabels'
import { areTagsAreSame } from '@/utils/tags'
import { generateRandomHexColor, listNames } from '@/utils/copy'
import { tagsAcross, withTagAcross } from '@/utils/appSecrets'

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

type TagState = 'all' | 'some' | 'none'

const STATE_ICON: Record<TagState, ReactNode> = {
  all: <FaCheckSquare className="text-emerald-500" />,
  some: <FaMinusSquare className="text-emerald-500" />,
  none: <FaSquare className="text-zinc-300 dark:text-zinc-700" />,
}

/**
 * A secret's tags in one env, or in several. Each env has its own: a tag is ticked when every env
 * given has it and shows a dash when only some do. Picking one adds it to all of them or takes it
 * off all of them, and leaves their other tags be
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

  // Each env's tags while the dialog is open, taken from the values as it opens
  const [draft, setDraft] = useState<Record<string, SecretTagType[]>>({})

  const single = values.length === 1
  const across = tagsAcross(values.map(({ env, tags }) => ({ envId: env.id!, tags })))
  const namesOf = (envIds: string[]) =>
    listNames(values.filter(({ env }) => envIds.includes(env.id!)).map(({ env }) => env.name!))

  const holders = (tagId: string) =>
    values
      .filter(({ env }) => draft[env.id!]?.some((tag) => tag.id === tagId))
      .map(({ env }) => env.id!)

  const stateOf = (tagId: string): TagState => {
    const held = holders(tagId).length
    return held === 0 ? 'none' : held === values.length ? 'all' : 'some'
  }

  const handleOpen = () => {
    getOrgTags({ variables: { orgId } })
    setDraft(Object.fromEntries(values.map(({ env, tags }) => [env.id!, tags])))
  }

  const handleClose = () => {
    const changed: Record<string, SecretTagType[]> = {}
    for (const { env, tags } of values) {
      const next = draft[env.id!]
      if (next && !areTagsAreSame(tags, next)) changed[env.id!] = next
    }
    if (Object.keys(changed).length > 0) onChange(changed)
  }

  if (!orgId) return null

  const envNames = listNames(values.map(({ env }) => env.name!))
  const kept =
    keptEnvNames.length > 0
      ? ` ${listNames(keptEnvNames)} ${keptEnvNames.length === 1 ? 'keeps its' : 'keep their'} own.`
      : ''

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
                    <FaRegCircle key={tag.id} className="text-[7px]" style={{ color: tag.color }} />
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
        {!single && (
          <p className="text-xs text-neutral-500">
            Applies to {envNames}. A dash marks a tag only some of them have.{kept}
          </p>
        )}
        <div className="grid grid-cols-2 sm:grid-cols-4">
          {orgTags?.secretTags.map((tag: SecretTagType) => {
            const state = stateOf(tag.id)
            return (
              <button
                key={tag.id}
                type="button"
                role="checkbox"
                aria-checked={state === 'some' ? 'mixed' : state === 'all'}
                onClick={() => setDraft((prev) => withTagAcross(prev, tag, state !== 'all'))}
                className="flex min-w-0 items-start gap-2 rounded-md p-2 text-left transition-colors ease hover:bg-zinc-200 dark:hover:bg-zinc-600"
              >
                <span className="flex h-[1.125rem] shrink-0 items-center">{STATE_ICON[state]}</span>
                <span className="min-w-0">
                  <span
                    className={clsx(
                      'block w-fit transition-opacity ease',
                      state === 'none' ? 'opacity-70' : 'opacity-100'
                    )}
                  >
                    <Tag tag={tag} />
                  </span>
                  {state === 'some' && (
                    <span className="mt-0.5 block truncate text-3xs text-neutral-500">
                      {namesOf(holders(tag.id))}
                    </span>
                  )}
                </span>
              </button>
            )
          })}
        </div>
        <div className="flex justify-end">
          <Button variant="primary" onClick={() => dialogRef.current?.closeModal()}>
            Done
          </Button>
        </div>
        <div className="border-t border-neutral-500/40 pt-4">
          <TagCreator orgId={orgId} />
        </div>
      </div>
    </GenericDialog>
  )
}
