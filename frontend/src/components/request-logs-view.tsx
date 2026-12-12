import type { ColumnDef } from "@tanstack/react-table"
import { useMemo } from "react"
import type { RequestLog } from "@/api/types"
import { Alert, AlertDescription, AlertTitle } from "@/components/reui/alert"
import { Badge } from "@/components/reui/badge"
import { RecordList } from "@/components/record-list"
import type { DataGridFeatures } from "@/components/reui/data-grid/data-grid"
import { Button } from "@/components/ui/button"
import { RefreshCwIcon, TriangleAlertIcon } from "lucide-react"

interface RequestLogsViewProps {
  logs: RequestLog[]
  loading: boolean
  error: string
  onRefresh: () => void
}

function formatDate(value: string) {
  return new Intl.DateTimeFormat("ru", {
    dateStyle: "short",
    timeStyle: "medium",
  }).format(new Date(value))
}

export function RequestLogsView({ logs, loading, error, onRefresh }: RequestLogsViewProps) {
  const columns = useMemo<ColumnDef<DataGridFeatures, RequestLog>[]>(
    () => [
      {
        accessorKey: "requested_at",
        header: "Время",
        cell: ({ row }) => (
          <span className="wrap-anywhere text-muted-foreground">
            {formatDate(row.original.requested_at)}
          </span>
        ),
        meta: { headerClassName: "w-[16%]" },
        enableSorting: true,
      },
      {
        accessorKey: "profile_name",
        header: "Профиль",
        cell: ({ row }) => (
          <div className="min-w-0">
            <p className="font-medium text-foreground">{row.original.profile_name}</p>
            <p className="text-xs text-muted-foreground">
              {row.original.request_type === "default" ? "Основной URL" : "URL профиля"}
            </p>
          </div>
        ),
        meta: { headerClassName: "w-[18%]" },
        enableSorting: true,
      },
      {
        accessorKey: "client_name",
        header: "Клиент",
        cell: ({ row }) => (
          <div className="min-w-0">
            <p className="font-medium text-foreground">{row.original.client_name}</p>
            <p
              className="max-w-72 truncate text-xs text-muted-foreground"
              title={row.original.user_agent}
            >
              {row.original.user_agent}
            </p>
          </div>
        ),
        meta: { headerClassName: "w-[27%]" },
        enableSorting: true,
      },
      {
        accessorKey: "ip_address",
        header: "IP",
        cell: ({ row }) => (
          <span className="wrap-anywhere font-mono text-xs">{row.original.ip_address}</span>
        ),
        meta: { headerClassName: "w-[14%]" },
      },
      {
        accessorKey: "status_code",
        header: "Результат",
        cell: ({ row }) => {
          const success = row.original.status_code >= 200 && row.original.status_code < 300
          return (
            <div className="min-w-0 space-y-1">
              <Badge variant={success ? "success-light" : "destructive-light"}>
                HTTP {row.original.status_code}
              </Badge>
              {row.original.error && (
                <p className="wrap-anywhere text-xs text-destructive" title={row.original.error}>
                  {row.original.error}
                </p>
              )}
            </div>
          )
        },
        meta: { headerClassName: "w-[15%]" },
        enableSorting: true,
      },
      {
        accessorKey: "node_count",
        header: "Серверы",
        cell: ({ row }) => <span className="font-medium tabular-nums">{row.original.node_count}</span>,
        meta: { headerClassName: "w-[9%]" },
        enableSorting: true,
      },
    ],
    [],
  )

  return (
    <RecordList
      columns={columns}
      loading={loading}
      records={logs}
      placeholder="Профиль, клиент, IP или код ответа"
      searchText={(row) =>
        [
          row.profile_name,
          row.client_name,
          row.ip_address,
          row.user_agent,
          row.status_code,
          row.error,
        ].join(" ")
      }
      initialSort={[{ id: "requested_at", desc: true }]}
      filters={{
        Успешные: (row) => row.status_code >= 200 && row.status_code < 300,
        Ошибки: (row) => row.status_code >= 400,
      }}
      empty="Запросов пока нет. Откройте ссылку профиля в клиенте и обновите журнал."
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
          <AlertTitle>Не удалось загрузить логи</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}
    </RecordList>
  )
}
