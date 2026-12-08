'use client'

import { useContext } from 'react'
import { organisationContext } from '@/contexts/organisationContext'
import { GetStarted } from '@/components/dashboard/GetStarted'

export default function AppsHome() {
  const { activeOrganisation: organisation } = useContext(organisationContext)

  return (
    <>
      <div className="text-black dark:text-white">
        <div className="flex h-full w-full gap-3 sm:gap-4 lg:gap-6">
          <div className="w-full space-y-6 sm:space-y-8 lg:space-y-12 p-3 sm:p-4 lg:p-6">
            <h1 className="text-lg sm:text-xl font-bold capitalize text-wrap">
              {organisation?.name} Home
            </h1>

            {organisation && (
              <div className="w-full">
                <GetStarted organisation={organisation} />
              </div>
            )}
          </div>
        </div>
      </div>
    </>
  )
}
