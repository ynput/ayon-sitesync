import axios from 'axios'
import { useState, useEffect } from 'react'
import { Section, TablePanel } from '@ynput/ayon-react-components'

import { DataTable } from 'primereact/datatable'
import { Column } from 'primereact/column'
import { MultiSelect } from 'primereact/multiselect'
import { FilterMatchMode } from 'primereact/api'
import { Dropdown } from 'primereact/dropdown';

import { formatStatus, SYNC_STATES } from './common'
import { formatErrorMessage } from './errorMessage'
import SiteSyncDetail from './detail'

/*
 * Utils
 */

const defaultParams = {
  first: 0,
  rows: 25,
  page: 0,
  sortField: 'folder',
  sortOrder: 1,
  filters: {
    folder: { value: '', matchMode: 'contains' },
    product: { value: '', matchMode: 'contains' },
    version: { value: '', matchMode: 'contains' },
    representation: { value: null, matchMode: FilterMatchMode.IN },
    localStatus: { value: null, matchMode: FilterMatchMode.IN },
    remoteStatus: { value: null, matchMode: FilterMatchMode.IN },
  },
  bothOnly: true
}

const textMatchModes = [
  { label: 'Contains', matchMode: FilterMatchMode.CONTAINS },
]
const selectMatchModes = [{ label: 'In', matchMode: FilterMatchMode.IN }]

const buildQueryString = (localSite, remoteSite, lazyParams) => {
  // TODO.... do this less ugly
  let url = `?localSite=${localSite}&remoteSite=${remoteSite}`
  url += `&pageLength=${lazyParams.rows}&page=${lazyParams.page + 1}`
  url += `&sortBy=${lazyParams.sortField}`
  url += `&sortDesc=${lazyParams.sortOrder === 1 ? 'true' : 'false'}`
  if (lazyParams.filters.folder && lazyParams.filters.folder.value)
    url += `&folderFilter=${lazyParams.filters.folder.value}`
  if (lazyParams.filters.product && lazyParams.filters.product.value)
    url += `&productFilter=${lazyParams.filters.product.value}`
  if (lazyParams.filters.version && lazyParams.filters.version.value)
    url += `&versionFilter=${lazyParams.filters.version.value}`
  if (
    lazyParams.filters.representation &&
    lazyParams.filters.representation.value
  ) {
    for (const val of lazyParams.filters.representation.value)
      url += `&repreNameFilter=${val}`
  }
  if (lazyParams.filters.localStatus && lazyParams.filters.localStatus.value) {
    for (const val of lazyParams.filters.localStatus.value)
      url += `&localStatusFilter=${val}`
  }
  if (
    lazyParams.filters.remoteStatus &&
    lazyParams.filters.remoteStatus.value
  ) {
    for (const val of lazyParams.filters.remoteStatus.value)
      url += `&remoteStatusFilter=${val}`
  }
  return url
}

/*
 * Main component
 */

const SiteSyncSummary = ({
  addonName,
  addonVersion,
  projectName,
  localSites,
  remoteSites,
  defaultLocalSite,
  defaultRemoteSite,
  names,
  totalCount,
}) => {
  const baseUrl = `/api/addons/${addonName}/${addonVersion}/${projectName}/state`
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [representations, setRepresentations] = useState([])
  const [selectedRepresentation, setSelectedRepresentation] = useState(null)
  const [selectedLocalSite, setSelectedLocalSite] =
    useState(defaultLocalSite)
  const [selectedRemoteSite, setSelectedRemoteSite] =
    useState(defaultRemoteSite)
  const [lazyParams, setLazyParams] = useState(defaultParams)

  useEffect(() => {
    if (!selectedLocalSite || !selectedRemoteSite)
      return

    const controller = new AbortController()
    setLoading(true)
    setError(null)
    setRepresentations([])
    axios
      .get(baseUrl + buildQueryString(selectedLocalSite,
                                      selectedRemoteSite,
                                      lazyParams),
        { signal: controller.signal })
      .then((response) => {
        if (!controller.signal.aborted)
          setRepresentations(response.data.representations)
      })
      .catch((error) => {
        if (!controller.signal.aborted)
          setError(formatErrorMessage(error))
      })
      .finally(() => {
        if (!controller.signal.aborted)
          setLoading(false)
      })

    return () => controller.abort()
  }, [baseUrl, selectedLocalSite, selectedRemoteSite, lazyParams])

  const updateSite = (event, siteType) => {
    if (siteType === 'local')
      setSelectedLocalSite(event.value)
    else
      setSelectedRemoteSite(event.value)

    setSelectedRepresentation(null)
    setLazyParams((params) => ({ ...params, first: 0, page: 0 }))
  }

  const onPage = (event) => {
    setLazyParams(event)
  }

  const onSort = (event) => {
    event['first'] = 0
    event['page'] = 0
    setLazyParams(event)
  }

  const onFilter = (event) => {
    event['first'] = 0
    event['page'] = 0
    setLazyParams(event)
  }

  const representationFilterTemplate = (options) => {
    return (
      <MultiSelect
        value={options.value}
        options={names}
        onChange={(e) => options.filterApplyCallback(e.value)}
        optionLabel="name"
        placeholder="Any"
        className="p-column-filter"
        maxSelectedLabels={1}
      />
    )
  }

  const statusFilterTemplate = (options) => {
    return (
      <MultiSelect
        value={options.value}
        options={SYNC_STATES}
        onChange={(e) => options.filterApplyCallback(e.value)}
        optionLabel="name"
        placeholder="Any"
        className="p-column-filter"
        maxSelectedLabels={1}
      />
    )
  }

  return (
    <Section>
      {selectedRepresentation && (
        <SiteSyncDetail
          projectName={projectName}
          addonName={addonName}
          addonVersion={addonVersion}
          localSite={selectedLocalSite}
          remoteSite={selectedRemoteSite}
          representationId={selectedRepresentation.representationId}
          onHide={() => {
            setSelectedRepresentation(null)
          }}
        />
      )}
      <Dropdown
            value={selectedLocalSite}
            onChange={(e) => updateSite(e, "local")}
            options={localSites} optionLabel="name"
            aria-label="Active site"
            placeholder="Active site" className="w-full md:w-14rem" />
      <Dropdown
            value={selectedRemoteSite}
            onChange={(e) => updateSite(e, "remote")}
            options={remoteSites} optionLabel="name"
            aria-label="Remote site"
            placeholder="Remote site" className="w-full md:w-14rem" />
      {error && <span role="alert">{error}</span>}
      {!selectedLocalSite || !selectedRemoteSite ? (
        <span role="status">
          {localSites.length === 0
            ? 'No active sites are available for your user.'
            : 'Select an active and remote site to display synchronization states.'}
        </span>
      ) : (
        <TablePanel loading={loading}>
          <DataTable
            scrollable
            responsive
            scrollHeight="flex"
            responsiveLayout="scroll"
            resizableColumns
            value={representations}
            dataKey="representationId"
            selectionMode="single"
            selection={selectedRepresentation}
            onSelectionChange={(e) => setSelectedRepresentation(e.value)}
            lazy
            paginator
            filterDisplay="row"
            first={lazyParams.first}
            rows={lazyParams.rows}
            totalRecords={totalCount}
            sortField={lazyParams.sortField}
            sortOrder={lazyParams.sortOrder}
            filters={lazyParams.filters}
            onPage={onPage}
            onSort={onSort}
            onFilter={onFilter}
          >
            <Column
              field="folder"
              header="Folder"
              sortable
              filter
              filterMatchModeOptions={textMatchModes}
            />
            <Column
              field="product"
              header="Product"
              sortable
              filter
              filterMatchModeOptions={textMatchModes}
            />
            <Column
              field="version"
              header="Version"
              sortable
              filter
              filterMatchModeOptions={textMatchModes}
              style={{ maxWidth: 150 }}
            />
            <Column
              field="representation"
              header="Representation"
              filter
              filterElement={representationFilterTemplate}
              filterMatchModeOptions={selectMatchModes}
            />
            <Column
              field="fileCount"
              header="File count"
              style={{ maxWidth: 100 }}
            />
            <Column
              field="localStatus"
              header="Local status"
              sortable
              filter
              filterElement={statusFilterTemplate}
              filterMatchModeOptions={selectMatchModes}
              body={(val) => formatStatus(val.localStatus)}
              style={{ maxWidth: 250 }}
            />
            <Column
              field="remoteStatus"
              header="Remote status"
              sortable
              filter
              filterElement={statusFilterTemplate}
              filterMatchModeOptions={selectMatchModes}
              body={(val) => formatStatus(val.remoteStatus)}
              style={{ maxWidth: 250 }}
            />
          </DataTable>
        </TablePanel>
      )}
    </Section>
  )
}

export default SiteSyncSummary
