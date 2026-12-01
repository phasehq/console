import { SecretTagType } from '@/apollo/graphql'
import { useLazyQuery, useMutation } from '@apollo/client'
import clsx from 'clsx'
import { useState, useEffect, useRef } from 'react'
import { FaCheckSquare, FaSquare, FaTags, FaPlus, FaPalette } from 'react-icons/fa'
import { FaCircle } from 'react-icons/fa6'
import { Tag } from '../Tag'
import { GetSecretTags } from '@/graphql/queries/secrets/getSecretTags.gql'
import { CreateNewSecretTag } from '@/graphql/mutations/environments/createSecretTag.gql'
import { Button, ButtonSize } from '../../common/Button'
import GenericDialog from '@/components/common/GenericDialog'
import { LabelFrom, iconBoxClass, labelClass } from './menuLabels'
import { areTagsAreSame } from '@/utils/tags'
import { generateRandomHexColor } from '@/utils/copy'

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

export const TagsDialog = (props: {
  orgId: string
  secretId: string
  secretName: string
  tags: Array<SecretTagType>
  handlePropertyChange: Function
  disabled?: boolean
  /** A fixed-width button (tag colors as dots, names in the tooltip) instead of the tag list */
  compact?: boolean
  /** Breakpoint from which the button shows its text label */
  labelFrom?: LabelFrom
  size?: ButtonSize
}) => {
  const {
    orgId,
    secretId,
    secretName,
    tags,
    handlePropertyChange,
    disabled,
    compact,
    labelFrom = '2xl',
    size,
  } = props
  const showTagList = tags.length > 0 && !compact

  const dialogRef = useRef<{ openModal: () => void; closeModal: () => void }>(null)

  const [getOrgTags, { data: orgTags }] = useLazyQuery(GetSecretTags)

  const [secretTags, setSecretTags] = useState<Array<SecretTagType>>(tags)

  useEffect(() => {
    setSecretTags(tags)
  }, [tags])

  const handleClose = () => {
    if (!areTagsAreSame(tags, secretTags)) {
      handlePropertyChange(secretId, 'tags', secretTags)
    }
  }

  const TagSelector = (props: { tag: SecretTagType }) => {
    const { id, name, color } = props.tag

    const isSelected = secretTags.map((secretTag) => secretTag.name).includes(name)

    const handleTagClick = () => {
      if (isSelected) {
        setSecretTags(secretTags.filter((tag) => tag.name !== name))
      } else setSecretTags([...secretTags, ...[{ id, name, color }]])
    }

    return (
      <div
        className="flex items-center gap-2 p-2 rounded-md cursor-pointer hover:bg-zinc-200 dark:hover:bg-zinc-600 transition-colors ease"
        onClick={handleTagClick}
      >
        {isSelected ? (
          <FaCheckSquare className="text-emerald-500" />
        ) : (
          <FaSquare className="text-zinc-300 dark:text-zinc-700" />
        )}
        <div className={clsx(isSelected ? 'opacity-100' : 'opacity-70', 'transition-opacity ease')}>
          <Tag tag={props.tag} />
        </div>
      </div>
    )
  }

  return (
    <>
      {showTagList && (
        <div
          className={clsx(
            'flex items-center gap-1.5',
            disabled ? 'cursor-not-allowed' : 'cursor-pointer'
          )}
          role="button"
          onClick={disabled ? undefined : () => dialogRef.current?.openModal()}
        >
          {tags.map((tag) => (
            <Tag key={tag.id} tag={tag} />
          ))}
        </div>
      )}

      <GenericDialog
        ref={dialogRef}
        title={`Update ${secretName} tags`}
        dialogTitle={
          <h3 className="text-sm font-medium leading-6 text-zinc-800 dark:text-zinc-200">
            Update <span className="font-mono ph-no-capture break-all">{secretName}</span> tags
          </h3>
        }
        buttonVariant="menu"
        buttonContent={
          showTagList ? undefined : (
            <>
              <span className={iconBoxClass(size)}>
                <FaTags />
              </span>{' '}
              {tags.length > 0 && (
                <span
                  className="flex items-center gap-0.5"
                  title={tags.map((tag) => tag.name).join(', ')}
                >
                  {tags.slice(0, 4).map((tag) => (
                    <FaCircle key={tag.id} className="text-[7px]" style={{ color: tag.color }} />
                  ))}
                  {tags.length > 4 && <span className="text-3xs">+{tags.length - 4}</span>}
                </span>
              )}
              <span className={labelClass(labelFrom, size)}>Tags</span>
            </>
          )
        }
        buttonProps={showTagList ? undefined : { tabIndex: -1, disabled, size }}
        onOpen={() => {
          getOrgTags({ variables: { orgId } })
          setSecretTags(tags)
        }}
        onClose={handleClose}
      >
        <div className="space-y-4 pt-4">
          <div className="grid grid-cols-4">
            {orgTags?.secretTags.map((tag: SecretTagType) => (
              <TagSelector key={tag.id} tag={tag} />
            ))}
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
    </>
  )
}
