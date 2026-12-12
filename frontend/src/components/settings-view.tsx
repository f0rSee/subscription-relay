import { useState } from "react"
import type { RelaySettings, RelaySettingsInput } from "@/api/types"
import { Alert, AlertDescription, AlertTitle } from "@/components/reui/alert"
import {
  Frame,
  FrameDescription,
  FrameHeader,
  FramePanel,
  FrameTitle,
} from "@/components/reui/frame"
import { DefaultDeviceSettingsForm } from "@/components/device-settings"
import { Skeleton } from "@/components/ui/skeleton"
import { Switch } from "@/components/ui/switch"
import {
  DatabaseZapIcon,
  ListFilterIcon,
  ScrollTextIcon,
  SmartphoneIcon,
  TriangleAlertIcon,
} from "lucide-react"

interface SettingsViewProps {
  settings: RelaySettings | null
  loading: boolean
  error: string
  onUpdate: (input: RelaySettingsInput) => Promise<void>
}

const settingItems = [
  {
    key: "deduplicate_servers",
    title: "Скрывать дубликаты",
    description:
      "Оставлять по одной копии сервера при объединении источников.",
    icon: ListFilterIcon,
  },
  {
    key: "request_logging_enabled",
    title: "Журнал запросов",
    description:
      "Записывать запросы подписок. При отключении старые записи сохранятся.",
    icon: ScrollTextIcon,
  },
  {
    key: "device_tracking_enabled",
    title: "Учёт устройств",
    description:
      "Обновлять список клиентов по IP-адресу и User-Agent при каждом запросе подписки.",
    icon: SmartphoneIcon,
  },
  {
    key: "auto_refresh_enabled",
    title: "Автообновление источников",
    description:
      "Обновлять устаревшие источники во время запроса профиля. Ручная синхронизация работает всегда.",
    icon: DatabaseZapIcon,
  },
] as const satisfies ReadonlyArray<{
  key: keyof RelaySettingsInput
  title: string
  description: string
  icon: typeof ListFilterIcon
}>

export function SettingsView({ settings, loading, error, onUpdate }: SettingsViewProps) {
  const [pendingKey, setPendingKey] = useState<keyof RelaySettingsInput | "">("")
  const [saveError, setSaveError] = useState("")

  async function update(key: keyof RelaySettingsInput, checked: boolean) {
    setPendingKey(key)
    setSaveError("")
    try {
      await onUpdate({ [key]: checked })
    } catch (reason) {
      setSaveError(reason instanceof Error ? reason.message : "Не удалось сохранить настройку")
    } finally {
      setPendingKey("")
    }
  }

  return (
    <div className="grid gap-6">
      {(error || saveError) && (
        <Alert variant="destructive" role="status">
          <TriangleAlertIcon aria-hidden="true" />
          <AlertTitle>Настройки не сохранены</AlertTitle>
          <AlertDescription>{saveError || error}</AlertDescription>
        </Alert>
      )}
      {loading || !settings ? (
        <div className="space-y-1">
          {settingItems.map((item) => (
            <Skeleton key={item.key} className="h-20 w-full rounded-lg" />
          ))}
        </div>
      ) : (
        <Frame stacked>
          {settingItems.map((item) => {
            const Icon = item.icon
            return (
              <FramePanel key={item.key} className="flex items-center gap-4">
                <div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-muted">
                  <Icon className="size-4 text-muted-foreground" aria-hidden="true" />
                </div>
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium">{item.title}</p>
                  <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
                    {item.description}
                  </p>
                </div>
                <Switch
                  size="sm"
                  checked={Boolean(settings[item.key])}
                  disabled={Boolean(pendingKey)}
                  aria-label={item.title}
                  onCheckedChange={(checked) => void update(item.key, checked)}
                />
              </FramePanel>
            )
          })}
        </Frame>
      )}
      {settings && !loading && (
        <Frame>
          <FrameHeader>
            <FrameTitle>Устройство по умолчанию</FrameTitle>
            <FrameDescription>
              Эти данные получают провайдеры, если в источнике не указано другое устройство.
            </FrameDescription>
          </FrameHeader>
          <FramePanel>
            <DefaultDeviceSettingsForm
              key={JSON.stringify(settings.default_device_settings)}
              initial={settings.default_device_settings}
              onSave={(value) => onUpdate({ default_device_settings: value })}
            />
          </FramePanel>
        </Frame>
      )}
      {pendingKey && (
        <p className="text-xs text-muted-foreground" role="status" aria-live="polite">
          Сохраняю…
        </p>
      )}
    </div>
  )
}
