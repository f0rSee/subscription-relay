import { useMemo, useState, type ReactNode } from "react"
import {
  flexRender,
  useTable,
  type ColumnDef,
  type PaginationState,
  type SortingState,
} from "@tanstack/react-table"
import { SearchIcon } from "lucide-react"
import {
  DataGrid,
  DataGridContainer,
  dataGridFeatures,
  getColumnHeaderLabel,
  type DataGridFeatures,
} from "@/components/reui/data-grid/data-grid"
import { DataGridPagination } from "@/components/reui/data-grid/data-grid-pagination"
import { DataGridScrollArea } from "@/components/reui/data-grid/data-grid-scroll-area"
import { DataGridTable } from "@/components/reui/data-grid/data-grid-table"
import { Frame, FrameHeader, FramePanel } from "@/components/reui/frame"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger } from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"

interface RecordListProps<T extends { id: string }> {
  records: T[]
  columns: ColumnDef<DataGridFeatures, T>[]
  loading: boolean
  placeholder: string
  searchText: (record: T) => string
  empty: string
  filters?: Record<string, (record: T) => boolean>
  initialSort?: SortingState
  pageSize?: number
  actions: ReactNode
  children?: ReactNode
}

export function RecordList<T extends { id: string }>({
  records,
  columns,
  loading,
  placeholder,
  searchText,
  empty,
  filters,
  initialSort = [],
  pageSize = 25,
  actions,
  children,
}: RecordListProps<T>) {
  const [query, setQuery] = useState("")
  const [filter, setFilter] = useState("Все статусы")
  const [sorting, setSorting] = useState(initialSort)
  const [pagination, setPagination] = useState<PaginationState>({ pageIndex: 0, pageSize })
  const data = useMemo(() => {
    const term = query.trim().toLowerCase()
    const matches = filters?.[filter]
    return records.filter(
      (row) => (!matches || matches(row)) && (!term || searchText(row).toLowerCase().includes(term)),
    )
  }, [records, query, filter, filters, searchText])
  const pageCount = Math.max(1, Math.ceil(data.length / pagination.pageSize))
  const table = useTable({
    features: dataGridFeatures,
    columns,
    data,
    pageCount,
    getRowId: (row: T) => row.id,
    state: {
      pagination: { ...pagination, pageIndex: Math.min(pagination.pageIndex, pageCount - 1) },
      sorting,
    },
    onPaginationChange: setPagination,
    onSortingChange: setSorting,
  })
  const message = records.length ? "Ничего не найдено. Измените условия поиска." : empty
  const sorts = [
    { value: "default", label: "По умолчанию", sorting: [] },
    ...table
      .getAllColumns()
      .filter((column) => column.columnDef.enableSorting)
      .flatMap((column) =>
        [false, true].map((desc) => ({
          value: column.id + (desc ? "-desc" : "-asc"),
          label: getColumnHeaderLabel(column) + (desc ? " ↓" : " ↑"),
          sorting: [{ id: column.id, desc }],
        })),
      ),
  ]
  const sort =
    sorts.find(
      (option) =>
        option.sorting[0]?.id === sorting[0]?.id && option.sorting[0]?.desc === sorting[0]?.desc,
    ) ?? sorts[0]

  return (
    <Frame spacing="sm">
      <FrameHeader className="flex-row flex-wrap items-center gap-2">
        {records.length > 0 && (
          <>
            <div className="relative min-w-48 flex-1">
              <SearchIcon aria-hidden className="absolute top-2 left-2.5 size-4 text-muted-foreground" />
              <Input
                type="search"
                aria-label={placeholder}
                placeholder={placeholder}
                className="pl-8"
                value={query}
                onChange={(event) => {
                  setQuery(event.target.value)
                  table.setPageIndex(0)
                }}
              />
            </div>
            {filters && (
              <Select
                value={filter}
                onValueChange={(value) => {
                  if (value) setFilter(value)
                  table.setPageIndex(0)
                }}
              >
                <SelectTrigger aria-label="Статус">{filter}</SelectTrigger>
                <SelectContent>
                  {["Все статусы", ...Object.keys(filters)].map((label) => (
                    <SelectItem key={label} value={label}>
                      {label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
            <Select
              value={sort.value}
              onValueChange={(value) => {
                setSorting(sorts.find((option) => option.value === value)?.sorting ?? [])
                table.setPageIndex(0)
              }}
            >
              <SelectTrigger aria-label="Сортировка">
                {sort.value === "default" ? "Сортировка" : sort.label}
              </SelectTrigger>
              <SelectContent>
                {sorts.map(({ value, label }) => (
                  <SelectItem key={value} value={value}>
                    {label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </>
        )}
        <div className="ml-auto">{actions}</div>
      </FrameHeader>
      {children}
      <FramePanel className="p-2!">
        <DataGrid
          table={table}
          recordCount={data.length}
          isLoading={loading && !records.length}
          loadingMode="skeleton"
          emptyMessage={message}
          tableLayout={{ headerBackground: true, rowBorder: true, width: "auto" }}
          tableClassNames={{
            base: "table-fixed",
            headerRow: "[&>th]:px-3 [&>th]:py-2",
            bodyRow: "[&>td]:px-3",
          }}
        >
          <div className="@container min-w-0 space-y-3">
            <DataGridContainer className="hidden @5xl:block">
              <DataGridScrollArea>
                <DataGridTable />
              </DataGridScrollArea>
            </DataGridContainer>
            <div className="divide-y @5xl:hidden">
              {loading && !records.length ? (
                <Skeleton className="h-52" />
              ) : !data.length ? (
                <p className="py-8 text-center text-sm text-muted-foreground">{message}</p>
              ) : (
                table.getRowModel().rows.map((row) => (
                  <dl key={row.id} className="grid grid-flow-row-dense grid-cols-2 gap-3 p-3 @xl:grid-cols-3">
                    {row.getVisibleCells().map((cell) => (
                      <div
                        key={cell.id}
                        className={
                          ["name", "traffic", "client_name", "ip_address"].includes(cell.column.id)
                            ? "col-span-2 min-w-0 @xl:col-span-1"
                            : "min-w-0"
                        }
                      >
                        <dt className="mb-1 text-xs text-muted-foreground">
                          {getColumnHeaderLabel(cell.column)}
                        </dt>
                        <dd className="text-sm wrap-anywhere">
                          {flexRender(cell.column.columnDef.cell, cell.getContext())}
                        </dd>
                      </div>
                    ))}
                  </dl>
                ))
              )}
            </div>
            {data.length > 5 && (
              <DataGridPagination
                rowsPerPageLabel="Строк"
                info="{from}–{to} из {count}"
                previousPageLabel="Предыдущая страница"
                nextPageLabel="Следующая страница"
                moreLimit={3}
              />
            )}
          </div>
        </DataGrid>
      </FramePanel>
    </Frame>
  )
}
