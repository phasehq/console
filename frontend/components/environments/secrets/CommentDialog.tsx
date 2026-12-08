import { EnvironmentType } from '@/apollo/graphql'
import { Button, ButtonSize } from '../../common/Button'
import clsx from 'clsx'
import { useState, useRef } from 'react'
import { FaHashtag } from 'react-icons/fa6'
import GenericDialog from '@/components/common/GenericDialog'
import { ToggleSwitch } from '@/components/common/ToggleSwitch'
import { listNames } from '@/utils/copy'
import { EnvLabel } from './EnvLabel'
import { LabelFrom, iconBoxClass, labelClass } from './menuLabels'

/** One env's comment on a secret */
export type EnvComment = { env: Partial<EnvironmentType>; comment: string }

/**
 * A secret's comment in one env, or in several. Each env has its own: where they agree one box
 * edits them all, and where they differ each env's shows, with a switch to give them all one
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
  const agree = values.every(({ comment }) => comment === values[0].comment)
  const written = values.filter(({ comment }) => comment !== '')

  // Taken from the values each time the dialog opens: they may have changed since it last did
  const [same, setSame] = useState(true)
  const [shared, setShared] = useState('')
  const [byEnv, setByEnv] = useState<Record<string, string>>({})

  const handleOpen = () => {
    setSame(agree)
    setShared(agree ? values[0]?.comment ?? '' : '')
    setByEnv(Object.fromEntries(values.map(({ env, comment }) => [env.id!, comment])))
  }

  const handleSameChange = () => {
    const drafts = values.map(({ env }) => byEnv[env.id!] ?? '')
    const draftsAgree = drafts.every((draft) => draft === drafts[0])
    if (!same) {
      // One for all: the comment they share, or else the first one written
      setShared(draftsAgree ? drafts[0] : drafts.find((draft) => draft.trim() !== '') ?? '')
    } else if (draftsAgree) {
      // Each env starts from the comment they shared
      setByEnv(Object.fromEntries(values.map(({ env }) => [env.id!, shared])))
    }
    setSame(!same)
  }

  const handleDone = () => {
    const changed: Record<string, string> = {}
    for (const { env, comment } of values) {
      const next = same ? shared : byEnv[env.id!] ?? comment
      if (next !== comment) changed[env.id!] = next
    }
    if (userCanUpdateSecrets && Object.keys(changed).length > 0) onChange(changed)
    dialogRef.current?.closeModal()
  }

  const envNames = listNames(values.map(({ env }) => env.name!))
  const kept =
    keptEnvNames.length > 0
      ? ` ${listNames(keptEnvNames)} ${keptEnvNames.length === 1 ? 'keeps its' : 'keep their'} own.`
      : ''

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
          {!single && userCanUpdateSecrets && (
            <label className="flex w-fit cursor-pointer items-center gap-2 text-xs text-zinc-700 dark:text-zinc-300">
              <ToggleSwitch value={same} onToggle={handleSameChange} size="sm" />
              Same comment in every environment{keptEnvNames.length > 0 && ' shown'}
            </label>
          )}

          {same ? (
            <div className="space-y-1.5">
              <textarea
                rows={5}
                value={shared}
                className="w-full ph-no-capture"
                onChange={(e) => setShared(e.target.value)}
                disabled={!userCanUpdateSecrets}
              />
              {!single && (
                <p className="text-xs text-neutral-500">
                  {agree
                    ? `Applies to ${envNames}.`
                    : `Applies to ${envNames}, in place of their own comments.`}
                  {kept}
                </p>
              )}
            </div>
          ) : (
            <div className="space-y-3">
              {values.map(({ env }) => (
                <div key={env.id} className="space-y-1">
                  <EnvLabel
                    env={env}
                    className="text-xs font-medium text-zinc-700 dark:text-zinc-300"
                  />
                  <textarea
                    rows={2}
                    value={byEnv[env.id!] ?? ''}
                    placeholder="No comment"
                    aria-label={`${env.name} comment`}
                    className="w-full ph-no-capture"
                    onChange={(e) => setByEnv((prev) => ({ ...prev, [env.id!]: e.target.value }))}
                    disabled={!userCanUpdateSecrets}
                  />
                </div>
              ))}
              {kept && <p className="text-xs text-neutral-500">{kept.trim()}</p>}
            </div>
          )}

          <div className="flex justify-end">
            <Button variant="secondary" onClick={handleDone}>
              Done
            </Button>
          </div>
        </div>
      </GenericDialog>
    </>
  )
}
