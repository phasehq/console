import { ApiOrganisationPlanChoices, RoleType } from '@/apollo/graphql'
import GenericDialog from '../common/GenericDialog'
import {
  parsePermissions,
  PermissionPolicy,
  customRolePolicyFromTemplate,
  roleGrantViolations,
  togglePolicyResourcePermission,
  userCanGrantPermission,
  userHasPermission,
} from '@/utils/access/permissions'
import { FaChevronDown, FaChevronRight, FaPlus } from 'react-icons/fa'
import { camelCaseToSpaces, getRandomCuratedColor, stringContainsCharacters } from '@/utils/copy'
import { GetRoles } from '@/graphql/queries/organisation/getRoles.gql'
import { CreateRole } from '@/graphql/mutations/access/createRole.gql'
import { Fragment, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { organisationContext } from '@/contexts/organisationContext'
import { useMutation, useQuery } from '@apollo/client'
import { Input } from '../common/Input'
import { Button } from '../common/Button'
import { toast } from 'react-toastify'
import { Disclosure, Listbox, Transition } from '@headlessui/react'
import clsx from 'clsx'
import { RoleLabel } from '../users/RoleLabel'
import { Textarea } from '../common/TextArea'
import { AccessTemplateSelector } from './AccessTemplateSelector'
import { PermissionToggle } from './PermissionToggle'
import { ColorPicker } from '../common/ColorPicker'
import { UpsellDialog } from '../settings/organisation/UpsellDialog'
import { PlanLabel } from '../settings/organisation/PlanLabel'

// Canonical display order for the managed role templates
const MANAGED_ROLE_ORDER = ['Owner', 'Admin', 'Manager', 'Developer', 'Service']

type RoleTemplateOption = {
  id: string
  name: string
  role?: RoleType
}

const EMPTY_TEMPLATE_OPTION: RoleTemplateOption = { id: '', name: 'Empty' }

export const CreateRoleDialog = () => {
  const { activeOrganisation: organisation } = useContext(organisationContext)

  const upsell = organisation?.plan === ApiOrganisationPlanChoices.Fr

  const { data: roleData, loading: roleDataPending } = useQuery(GetRoles, {
    variables: { orgId: organisation?.id },
    skip: !organisation,
  })

  const [createRole, { loading: createIsPending }] = useMutation(CreateRole)

  const dialogRef = useRef<{ closeModal: () => void }>(null)

  const ownerRole = roleData?.roles.find((role: RoleType) => role.name === 'Owner')

  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [color, setColor] = useState(getRandomCuratedColor())
  const [rolePolicy, setRolePolicy] = useState<PermissionPolicy | null>(null)
  const [templateOptionId, setTemplateOptionId] = useState('')

  const setEmptyPolicy = () => {
    const emptyPolicy = structuredClone(parsePermissions(ownerRole.permissions))!
    Object.entries(emptyPolicy.permissions).forEach(([key]) => {
      emptyPolicy.permissions[key] = []
    })
    Object.entries(emptyPolicy.app_permissions).forEach(([key]) => {
      emptyPolicy.app_permissions[key] = []
    })
    emptyPolicy.global_access = false

    setRolePolicy(emptyPolicy)
  }

  const reset = () => {
    setEmptyPolicy()
    setName('')
    setDescription('')
    setTemplateOptionId('')
  }

  useEffect(() => {
    if (roleData) {
      setEmptyPolicy()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [roleData, ownerRole])

  const actionIsValid = (resource: string, action: string, isAppResource?: boolean) =>
    userHasPermission(ownerRole.permissions, resource, action, isAppResource)

  // Grant ceiling: permissions outside the viewer's own role can't be granted
  const actorPolicy = useMemo(
    () => parsePermissions(organisation?.role?.permissions ?? ''),
    [organisation?.role?.permissions]
  )

  const actionIsGrantable = (resource: string, action: string, isAppResource?: boolean) =>
    userCanGrantPermission(actorPolicy, resource, action, !!isAppResource)

  const grantableActionsFor = (resource: string, isAppResource?: boolean) =>
    ['read', 'create', 'update', 'delete'].filter((action) =>
      actionIsGrantable(resource, action, isAppResource)
    )

  const managedRoles = useMemo(
    () =>
      ((roleData?.roles ?? []) as (RoleType | null)[])
        .filter((role) => !!role?.isDefault)
        .sort(
          (a, b) =>
            MANAGED_ROLE_ORDER.indexOf(a?.name ?? '') - MANAGED_ROLE_ORDER.indexOf(b?.name ?? '')
        )
        .map((role) => role as RoleType),
    [roleData]
  )

  const templateOptions = useMemo<RoleTemplateOption[]>(
    () => [
      EMPTY_TEMPLATE_OPTION,
      ...managedRoles.map((role) => ({ id: role.id, name: role.name ?? '', role })),
    ],
    [managedRoles]
  )

  const selectedTemplate =
    templateOptions.find((option) => option.id === templateOptionId) ?? EMPTY_TEMPLATE_OPTION

  // A template is only selectable when its policy fits inside the viewer's
  // own grant ceiling; global_access is stripped for custom roles anyway.
  const templateIsGrantable = (role: RoleType) => {
    const policy = customRolePolicyFromTemplate(role.permissions)
    return !!policy && roleGrantViolations(actorPolicy, policy).length === 0
  }

  const handleTemplateChange = (option: RoleTemplateOption) => {
    setTemplateOptionId(option.id)

    if (!option.role) {
      setEmptyPolicy()
      return
    }

    const policy = customRolePolicyFromTemplate(option.role.permissions)
    if (policy) setRolePolicy(policy)
  }

  const handleUpdateResourcePermission = (
    resource: string,
    action: string,
    isAppResource: boolean = false
  ) => {
    setRolePolicy((prevPolicy) => {
      const updatedPolicy = togglePolicyResourcePermission(prevPolicy!, {
        resource,
        action,
        isAppResource,
      })

      return updatedPolicy
    })
  }

  const handleToggleGlobalAccess = () => {
    setRolePolicy((prevPolicy) => {
      const updatedPolicy = togglePolicyResourcePermission(prevPolicy!, {
        toggleGlobalAccess: true,
      })

      return updatedPolicy
    })
  }

  const handleCreateRole = async (e: { preventDefault: () => void }) => {
    e.preventDefault()

    if (!stringContainsCharacters(name)) {
      toast.error('Role name must contain at least one non-space character!')
      return false
    }

    const created = await createRole({
      variables: {
        name,
        description,
        color,
        permissions: JSON.stringify(rolePolicy),
        organisationId: organisation!.id,
      },
      refetchQueries: [{ query: GetRoles, variables: { orgId: organisation!.id } }],
    })

    if (created.data.createCustomRole.role.id) {
      if (dialogRef.current) dialogRef.current.closeModal()
      reset()
      toast.success('Created new role!')
    }
  }

  if (upsell)
    return (
      <UpsellDialog
        targetPlan={ApiOrganisationPlanChoices.Pr}
        buttonLabel={
          <>
            <FaPlus /> Create Role <PlanLabel plan={ApiOrganisationPlanChoices.Pr} />
          </>
        }
      />
    )

  if (!rolePolicy || roleDataPending) return <></>

  return (
    <GenericDialog
      title="Create a new Role"
      buttonContent={
        <>
          <FaPlus /> Create Role
        </>
      }
      buttonVariant="primary"
      size="lg"
      ref={dialogRef}
    >
      <form onSubmit={handleCreateRole}>
        <div className="divide-y divide-neutral-500/40 max-h-[85vh] overflow-y-auto">
          <div className="flex items-start justify-between w-full py-4 ">
            <div className="w-full">
              <div className="flex items-center gap-4">
                <div className="w-full max-w-xs">
                  <Input
                    value={name}
                    setValue={setName}
                    label="Role name"
                    required
                    maxLength={32}
                  />
                </div>
                <div className="space-y-2">
                  <label className="block text-neutral-500 text-sm mb-2" htmlFor="colorpicker">
                    Label color
                  </label>{' '}
                  <ColorPicker color={color!} setColor={setColor} />
                </div>
              </div>
              <div className="w-full py-4">
                <Textarea
                  value={description}
                  setValue={setDescription}
                  label="Description"
                  maxLength={128}
                />
              </div>
            </div>
            {name && (
              <div className="flex flex-col items-end gap-1 shrink-0">
                <div className="text-sm text-neutral-500">This role will appear as:</div>
                <RoleLabel role={{ name, color, id: '' }} />
              </div>
            )}
          </div>

          <div className="py-4">
            <div className="flex items-center justify-between gap-4">
              <div>
                <div className="text-sm text-zinc-900 dark:text-zinc-100 font-medium">
                  Start from
                </div>
                <div className="text-neutral-500 text-sm">
                  Pre-fill the permission tables from a managed role, then adjust as needed
                </div>
              </div>
              <Listbox value={selectedTemplate} onChange={handleTemplateChange}>
                <div className="relative">
                  <Listbox.Button className="px-3 py-1.5 flex items-center justify-between gap-3 text-sm rounded-md cursor-pointer w-48 bg-zinc-100 dark:bg-zinc-800 ring-1 ring-inset ring-neutral-500/40 text-zinc-700 dark:text-zinc-300">
                    <span className="truncate">{selectedTemplate.name}</span>
                    <FaChevronDown className="text-neutral-500 shrink-0" />
                  </Listbox.Button>
                  <Listbox.Options className="bg-zinc-200 dark:bg-zinc-800 text-zinc-900 dark:text-zinc-100 p-2 w-56 rounded-md shadow-2xl absolute right-0 top-full mt-1 z-10 focus:outline-none">
                    {templateOptions.map((option) => {
                      const grantable = !option.role || templateIsGrantable(option.role)
                      return (
                        <Listbox.Option
                          key={option.id || 'empty'}
                          value={option}
                          disabled={!grantable}
                          as={Fragment}
                        >
                          {({ active, selected }) => (
                            <div
                              className={clsx(
                                'flex items-center gap-2 px-2 py-1.5 rounded-md text-sm',
                                active && grantable && 'bg-zinc-300 dark:bg-zinc-700',
                                selected && 'font-semibold',
                                grantable ? 'cursor-pointer' : 'opacity-40 cursor-not-allowed'
                              )}
                              title={
                                grantable
                                  ? undefined
                                  : 'This role includes permissions your own role does not'
                              }
                            >
                              {option.role ? (
                                <RoleLabel role={option.role} />
                              ) : (
                                <span>{option.name}</span>
                              )}
                            </div>
                          )}
                        </Listbox.Option>
                      )
                    })}
                  </Listbox.Options>
                </div>
              </Listbox>
            </div>
          </div>

          <div>
            <Disclosure
              as="div"
              defaultOpen={false}
              className="flex flex-col divide-y divide-neutral-500/30 w-full"
            >
              {({ open }) => (
                <>
                  <Disclosure.Button>
                    <div
                      className={clsx(
                        'p-2 flex justify-between items-center gap-8 transition ease w-full'
                      )}
                    >
                      <div className="py-4 text-sm text-left">
                        <div className="text-zinc-900 dark:text-zinc-100 font-medium">
                          Organisation permissions
                        </div>
                        <div className="text-neutral-500">
                          Manage access to resources and actions across the Organisation
                        </div>
                      </div>
                      <FaChevronRight
                        className={clsx(
                          'transform transition ease text-neutral-500',
                          open ? 'rotate-90' : 'rotate-0'
                        )}
                      />
                    </div>
                  </Disclosure.Button>

                  <Transition
                    enter="transition-all duration-300 ease-out"
                    enterFrom="max-h-0 opacity-0"
                    enterTo="max-h-screen opacity-100"
                    leave="transition-all duration-200 ease-out"
                    leaveFrom="max-h-screen opacity-100"
                    leaveTo="max-h-0 opacity-0"
                  >
                    <Disclosure.Panel>
                      <table className="table-auto min-w-full divide-y divide-zinc-500/40">
                        <thead>
                          <tr>
                            <th className="px-6 py-3 text-xs font-medium text-gray-500 uppercase tracking-wider">
                              Resource
                            </th>
                            <th className="px-6 py-3 text-xs font-medium text-gray-500 uppercase tracking-wider">
                              Access
                            </th>

                            <th className="px-6 py-3 text-center text-xs font-medium text-gray-500 uppercase tracking-wider">
                              Read
                            </th>
                            <th className="px-6 py-3 text-center text-xs font-medium text-gray-500 uppercase tracking-wider">
                              Create
                            </th>
                            <th className="px-6 py-3 text-center text-xs font-medium text-gray-500 uppercase tracking-wider">
                              Update
                            </th>
                            <th className="px-6 py-3 text-center text-xs font-medium text-gray-500 uppercase tracking-wider">
                              Delete
                            </th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-zinc-500/20">
                          {Object.entries(rolePolicy?.permissions!).map(([resource, actions]) => (
                            <tr key={resource}>
                              <td className="px-4 py-2.5 text-xs text-zinc-700 dark:text-zinc-300">
                                {camelCaseToSpaces(resource)}
                              </td>

                              <td className="relative">
                                <AccessTemplateSelector
                                  rolePolicy={rolePolicy}
                                  setRolePolicy={setRolePolicy}
                                  resource={resource}
                                  isAppResource={false}
                                  grantableActions={grantableActionsFor(resource)}
                                />
                              </td>

                              {['read', 'create', 'update', 'delete'].map((action) =>
                                actionIsValid(resource, action) ? (
                                  <PermissionToggle
                                    key={action}
                                    isActive={actions.includes(action)}
                                    onToggle={() =>
                                      handleUpdateResourcePermission(resource, action)
                                    }
                                    disabled={!actionIsGrantable(resource, action)}
                                    title={
                                      actionIsGrantable(resource, action)
                                        ? undefined
                                        : 'Your role does not include this permission'
                                    }
                                  />
                                ) : (
                                  <td key={action} className="text-center"></td>
                                )
                              )}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </Disclosure.Panel>
                  </Transition>
                </>
              )}
            </Disclosure>
          </div>

          <div>
            <Disclosure
              as="div"
              defaultOpen={false}
              className="flex flex-col divide-y divide-neutral-500/30 w-full"
            >
              {({ open }) => (
                <>
                  <Disclosure.Button>
                    <div
                      className={clsx(
                        'p-2 flex justify-between items-center gap-8 transition ease w-full'
                      )}
                    >
                      <div className="py-4 text-sm text-left">
                        <div className="text-zinc-900 dark:text-zinc-100 font-medium">
                          App permissions
                        </div>
                        <div className="text-neutral-500">
                          Manage access to resources and actions within Apps
                        </div>
                      </div>
                      <FaChevronRight
                        className={clsx(
                          'transform transition ease text-neutral-500',
                          open ? 'rotate-90' : 'rotate-0'
                        )}
                      />
                    </div>
                  </Disclosure.Button>

                  <Transition
                    enter="transition-all duration-300 ease-out"
                    enterFrom="max-h-0 opacity-0"
                    enterTo="max-h-screen opacity-100"
                    leave="transition-all duration-300 ease-out"
                    leaveFrom="max-h-screen opacity-100"
                    leaveTo="max-h-0 opacity-0"
                  >
                    <Disclosure.Panel>
                      <table className="table-auto min-w-full divide-y divide-zinc-500/40">
                        <thead>
                          <tr>
                            <th className="px-6 py-3 text-xs font-medium text-gray-500 uppercase tracking-wider">
                              Resource
                            </th>
                            <th className="px-6 py-3 text-xs font-medium text-gray-500 uppercase tracking-wider">
                              Access
                            </th>
                            <th className="px-6 py-3 text-center text-xs font-medium text-gray-500 uppercase tracking-wider">
                              Read
                            </th>
                            <th className="px-6 py-3 text-center text-xs font-medium text-gray-500 uppercase tracking-wider">
                              Create
                            </th>
                            <th className="px-6 py-3 text-center text-xs font-medium text-gray-500 uppercase tracking-wider">
                              Update
                            </th>
                            <th className="px-6 py-3 text-center text-xs font-medium text-gray-500 uppercase tracking-wider">
                              Delete
                            </th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-zinc-500/20">
                          {Object.entries(rolePolicy?.app_permissions!).map(
                            ([resource, actions]) => (
                              <tr key={resource}>
                                <td className="px-4 py-2.5 text-xs text-zinc-700 dark:text-zinc-300">
                                  {camelCaseToSpaces(resource)}
                                </td>
                                <td>
                                  <AccessTemplateSelector
                                    rolePolicy={rolePolicy}
                                    setRolePolicy={setRolePolicy}
                                    resource={resource}
                                    isAppResource={true}
                                    grantableActions={grantableActionsFor(resource, true)}
                                  />
                                </td>
                                {['read', 'create', 'update', 'delete'].map((action) =>
                                  actionIsValid(resource, action, true) ? (
                                    <PermissionToggle
                                      key={action}
                                      isActive={actions.includes(action)}
                                      onToggle={() =>
                                        handleUpdateResourcePermission(resource, action, true)
                                      }
                                      disabled={!actionIsGrantable(resource, action, true)}
                                      title={
                                        actionIsGrantable(resource, action, true)
                                          ? undefined
                                          : 'Your role does not include this permission'
                                      }
                                    />
                                  ) : (
                                    <td key={action} className="text-center"></td>
                                  )
                                )}
                              </tr>
                            )
                          )}
                        </tbody>
                      </table>
                    </Disclosure.Panel>
                  </Transition>
                </>
              )}
            </Disclosure>
          </div>

          {/* <div className="px-2 pt-4 flex items-center gap-10 justify-between">
            <div>
              <div className="text-zinc-900 dark:text-zinc-100 font-medium text-sm">
                Global Access
              </div>
              <div className="text-neutral-500 text-sm">
                Grant implicit access to all Apps and Environments within the organisation. Useful
                for &quot;Admin&quot; type roles
              </div>
            </div>
            <div className="flex justify-start items-center gap-2 pt-4">
              <ToggleSwitch value={rolePolicy.global_access} onToggle={handleToggleGlobalAccess} />
            </div>
          </div> */}
        </div>

        <div className="flex justify-end items-center gap-2 pt-6">
          <Button type="submit" variant="primary" isLoading={createIsPending}>
            Create Role
          </Button>
        </div>
      </form>
    </GenericDialog>
  )
}
