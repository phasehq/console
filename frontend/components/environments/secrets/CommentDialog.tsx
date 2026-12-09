import { EnvironmentType } from '@/apollo/graphql'
import { Button, ButtonSize } from '../../common/Button'
import clsx from 'clsx'
import { useState, useRef } from 'react'
import { FaHashtag } from 'react-icons/fa6'
import GenericDialog from '@/components/common/GenericDialog'
import { envScope, keptOwn } from '@/utils/copy'
import { EnvChip, EnvLabel } from './EnvLabel'
import { LabelFrom, iconBoxClass, labelClass } from './menuLabels'

/** One env's comment on a secret */
export type EnvComment = { env: Partial<EnvironmentType>; comment: string }

/** Each distinct comment once, with the envs that have it: the most used first, none last */
const commentGroups = (values: EnvComment[]) => {
  const byComment = new Map<string, Partial<EnvironmentType>[]>()
  for (const { env, comment } of values) {
    byComment.set(comment, [...(byComment.get(comment) ?? []), env])
  }
  return [...byComment.entries()]
    .map(([comment, envs]) => ({ comment, envs }))
    .sort(
      (a, b) => Number(a.comment === '') - Number(b.comment === '') || b.envs.length - a.envs.length
    )
}

/**
 * A secret's comment in one env, or in several. Each env has its own: where they agree one box
 * edits them all. Where they differ each comment shows once, read-only, with the envs that have
 * it, and one comment can be written to replace them all
 */
export const CommentDialog = (props: {
  secretName: string
  values: EnvComment[]
  /** The comments that changed, by env id */
  onChange: (byEnv: Record<string, string>) => void
  userCanUpdateSecrets: boolean
  /** Envs holding the secret that aren't among `values`: they keep their comments */
  keptEnvNames?: string[]
  /** Breakpoint from which the button shows its text label */
  labelFrom?: LabelFrom
  size?: ButtonSize
}) => {
  const {
    secretName,
    values,
    onChange,
    userCanUpdateSecrets,
    keptEnvNames = [],
    labelFrom = '2xl',
    size,
  } = props

  const dialogRef = useRef<{ closeModal: () => void }>(null)

  const single = values.length === 1
  const groups = commentGroups(values)
  const agree = groups.length <= 1
  const written = values.filter(({ comment }) => comment !== '')

  // Taken from the values each time the dialog opens: they may have changed since it last did
  const [writing, setWriting] = useState(true)
  const [text, setText] = useState('')

  // Where they differ, one for all starts from the comment most of them have
  const startingText = () => groups[0]?.comment ?? ''

  const handleOpen = () => {
    setWriting(agree)
    setText(startingText())
  }

  const handleSave = () => {
    const changed: Record<string, string> = {}
    for (const { env, comment } of values) {
      if (text !== comment) changed[env.id!] = text
    }
    if (userCanUpdateSecrets && Object.keys(changed).length > 0) onChange(changed)
    dialogRef.current?.closeModal()
  }

  const handleCancel = () => {
    setWriting(false)
    setText(startingText())
  }

  const scope = envScope(
    values.map(({ env }) => env.name!),
    keptEnvNames.length > 0
  )
  const kept = keptOwn(keptEnvNames)

  // The comment, or each env's where they differ
  const tooltip =
    written.length === 0
      ? `Update ${secretName} comment`
      : agree
        ? values[0].comment
        : written.map(({ env, comment }) => `${env.name}: ${comment}`).join('\n')

  return (
    <>
      <GenericDialog
        ref={dialogRef}
        title={tooltip}
        dialogTitle={
          <div className="min-w-0 space-y-1">
            <h3 className="text-sm font-medium leading-6 text-zinc-800 dark:text-zinc-200">
              Update <span className="font-mono ph-no-capture break-all">{secretName}</span> comment
            </h3>
            {single && <EnvLabel env={values[0].env} className="text-xs text-neutral-500" />}
          </div>
        }
        buttonVariant="menu"
        buttonContent={
          <>
            <span className={iconBoxClass(size)}>
              <FaHashtag className={clsx(written.length > 0 && 'text-emerald-500')} />
            </span>
            <span className={labelClass(labelFrom, size)}>Comment</span>
          </>
        }
        buttonProps={{ tabIndex: -1, classString: 'min-w-0', size }}
        buttonWrapperClass="min-w-0"
        onOpen={handleOpen}
      >
        <div className="space-y-3 pt-4">
          {writing ? (
            <>
              <textarea
                rows={5}
                value={text}
                className="w-full ph-no-capture"
                onChange={(e) => setText(e.target.value)}
                disabled={!userCanUpdateSecrets}
              />
              {!single && (
                <p className="text-xs text-neutral-500">
                  {agree ? `Applies to ${scope}.` : `Replaces the comment in ${scope}.`}
                  {kept && ` ${kept}`}
                </p>
              )}
              <div className="flex justify-end gap-2">
                {!agree && (
                  <Button variant="secondary" onClick={handleCancel}>
                    Cancel
                  </Button>
                )}
                <Button variant="primary" onClick={handleSave}>
                  {agree ? 'Done' : 'Save'}
                </Button>
              </div>
            </>
          ) : (
            <>
              <p className="text-xs text-neutral-500">
                Each environment{keptEnvNames.length > 0 && ' shown'} has its own comment.
              </p>
              <ul className="divide-y divide-neutral-500/20 rounded-lg ring-1 ring-inset ring-neutral-500/20">
                {groups.map(({ comment, envs }) => (
                  <li key={comment} className="space-y-1.5 px-3 py-2">
                    {comment ? (
                      <p className="whitespace-pre-wrap break-words text-xs text-zinc-800 ph-no-capture dark:text-zinc-200">
                        {comment}
                      </p>
                    ) : (
                      <p className="text-xs italic text-neutral-500">No comment</p>
                    )}
                    <div className="flex flex-wrap gap-1">
                      {envs.map((env) => (
                        <EnvChip key={env.id} env={env} />
                      ))}
                    </div>
                  </li>
                ))}
              </ul>
              {userCanUpdateSecrets && (
                <p className="text-xs text-neutral-500">
                  To change one environment&apos;s comment, use its value&apos;s menu.
                </p>
              )}
              <div className="flex justify-end gap-2">
                {userCanUpdateSecrets && (
                  <Button variant="secondary" onClick={() => setWriting(true)}>
                    Write one for all
                  </Button>
                )}
                <Button variant="primary" onClick={() => dialogRef.current?.closeModal()}>
                  Done
                </Button>
              </div>
            </>
          )}
        </div>
      </GenericDialog>
    </>
  )
}
