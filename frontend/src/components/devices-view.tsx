import type { ColumnDef } from "@tanstack/react-table"
import { useMemo } from "react"
import type { ClientDevice } from "@/api/types"
import { Alert, AlertDescription, AlertTitle } from "@/components/reui/alert"
import { Badge } from "@/components/reui/badge"
import { RecordList } from "@/components/record-list"
import type { DataGridFeatures } from "@/components/reui/data-grid/data-grid"
import { Button } from "@/components/ui/button"
import { RefreshCwIcon, TriangleAlertIcon } from "lucide-react"

interface DevicesViewProps {
  devices: ClientDevice[]
  loading: boolean
  error: string
  onRefresh: () => void
}

function formatDate(value: string) {
  return new Intl.DateTimeFormat("ru", {
    dateStyle: "short",
    timeStyle: "short",
  }).format(new Date(value))
}

export function DevicesView({ devices, loading, error, onRefresh }: DevicesViewProps) {
  const columns = useMemo<ColumnDef<DataGridFeatures, ClientDevice>[]>(
    () => [
      {
        accessorKey: "name",
        header: "Устройство",
        cell: ({ row }) => (
          <div className="min-w-0">
            <p className="font-medium text-foreground">{row.original.name}</p>
            <p
              className="max-w-80 truncate text-xs text-muted-foreground"
              title={row.original.user_agent}
            >
              {row.original.user_agent}
            </p>
          </div>
        ),
        meta: { headerClassName: "w-[25%]" },
        enableSorting: true,
      },
      {
        accessorKey: "ip_address",
        header: "IP",
        cell: ({ row }) => (
          <span className="wrap-anywhere font-mono text-xs">{row.original.ip_address}</span>
        ),
        meta: { headerClassName: "w-[13%]" },
      },
      {
        accessorKey: "last_profile_name",
        header: "Профиль",
        cell: ({ row }) => row.original.last_profile_name ?? "—",
        meta: { headerClassName: "w-[15%]" },
        enableSorting: true,
      },
      {
        accessorKey: "request_count",
        header: "Запросы",
        cell: ({ row }) => (
          <span className="font-medium tabular-nums">{row.original.request_count}</span>
        ),
        meta: { headerClassName: "w-[8%]" },
        enableSorting: true,
      },
      {
        accessorKey: "last_status_code",
        header: "Статус",
        cell: ({ row }) => {
          const status = row.original.last_status_code
          if (status === null) return "—"
          const success = status >= 200 && status < 300
          return <Badge variant={success ? "success-light" : "destructive-light"}>HTTP {status}</Badge>
        },
        meta: { headerClassName: "w-[12%]" },
        enableSorting: true,
      },
      {
        accessorKey: "first_seen_at",
        header: "Первый запрос",
        cell: ({ row }) => (
          <span className="wrap-anywhere text-muted-foreground">
            {formatDate(row.original.first_seen_at)}
          </span>
        ),
        meta: { headerClassName: "w-[14%]" },
        enableSorting: true,
      },
      {
        accessorKey: "last_seen_at",
        header: "Последний запрос",
        cell: ({ row }) => (
          <span className="wrap-anywhere text-muted-foreground">
            {formatDate(row.original.last_seen_at)}
          </span>
        ),
        meta: { headerClassName: "w-[14%]" },
        enableSorting: true,
      },
    ],
    [],
  )

  return (
    <RecordList
      columns={columns}
      loading={loading}
      records={devices}
      placeholder="Устройство, IP или профиль"
      searchText={(row) => [row.name, row.ip_address, row.user_agent, row.last_profile_name].join(" ")}
      initialSort={[{ id: "last_seen_at", desc: true }]}
      empty="Устройства появятся после первого запроса подписки."
      actions={
        <Button type="button" size="sm" variant="outline" onClick={onRefresh} disabled={loading}>
          <RefreshCwIcon className={loading ? "animate-spin" : ""} aria-hidden="true" />
          Обновить
        </Button>
      }
    >
      {error && (
        <Alert variant="destructive" className="mb-2" role="status">
          <TriangleAlertIcon aria-hidden="true" />
          <AlertTitle>Не удалось загрузить устройства</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}
    </RecordList>
  )
}
