import { useState, useEffect } from 'react'
import axios from 'axios'
import { Section } from '@ynput/ayon-react-components'

import { formatErrorMessage } from './errorMessage'
import SiteSyncSummary from './summary'


const SiteSyncPage = ({projectName, addonName, addonVersion}) => {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const baseUrl = `/api/addons/${addonName}/${addonVersion}/${projectName}`

  useEffect(() => {
    if (!projectName || !addonName || !addonVersion)
      return

    const controller = new AbortController()
    setData(null)
    setError(null)
    Promise.all([
      axios.get(`${baseUrl}/get_user_sites`, {
        signal: controller.signal,
      }),
      axios.get(`${baseUrl}/params`, { signal: controller.signal }),
    ])
      .then(([sites, params]) => {
        if (controller.signal.aborted)
          return
        const activeSites = sites.data?.active_site ?? sites.data?.activeSite
        const remoteSites = sites.data?.remote_site ?? sites.data?.remoteSite
        if (
          !Array.isArray(activeSites) || !activeSites.every((site) => typeof site === 'string') ||
          !Array.isArray(remoteSites) || !remoteSites.every((site) => typeof site === 'string')
        ) {
          throw new Error('SiteSync /get_user_sites returned invalid active or remote site lists.')
        }
        if (
          !Array.isArray(params.data?.names) ||
          !params.data.names.every((name) => typeof name === 'string')
        ) {
          throw new Error('SiteSync /params returned invalid representation names.')
        }
        setData({
          baseUrl,
          sites: {
            active_site: activeSites,
            remote_site: remoteSites,
            default_active_site: sites.data.default_active_site ?? sites.data.defaultActiveSite,
            default_remote_site: sites.data.default_remote_site ?? sites.data.defaultRemoteSite,
          },
          params: params.data,
        })
      })
      .catch((error) => {
        if (!controller.signal.aborted) {
          setError(formatErrorMessage(error))
        }
      })

    return () => controller.abort()
  }, [baseUrl, projectName, addonName, addonVersion])

  if (error)
    return <Section><span role="alert">{error}</span></Section>

  if (!data || data.baseUrl !== baseUrl)
    return <Section>Loading SiteSync settings...</Section>

  const { sites, params } = data
  const toOptions = (values) => values.map((value) => ({ name: value, value }))

  return (
    <SiteSyncSummary
      key={baseUrl}
      addonName={addonName}
      addonVersion={addonVersion}
      projectName={projectName}
      localSites={toOptions(sites.active_site)}
      remoteSites={toOptions(sites.remote_site)}
      defaultLocalSite={sites.default_active_site ?? sites.active_site[0] ?? null}
      defaultRemoteSite={sites.default_remote_site ?? sites.remote_site[0] ?? null}
      names={toOptions(params.names)}
      totalCount={params.count}
    />
  )
}

export default SiteSyncPage
