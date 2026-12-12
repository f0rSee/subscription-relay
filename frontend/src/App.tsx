import { useCallback, useEffect, useState } from "react"
import { api, ApiError, setCsrfToken } from "@/api/client"
import type {
  AuthSession,
  ClientDevice,
  DashboardSummary,
  DeviceSettings,
  Profile,
  ProfileInput,
  ProfileNode,
  ProfileUpdateInput,
  RelaySettings,
  RelaySettingsInput,
  RequestLog,
  Subscription,
  SubscriptionInput,
  UpstreamProxy,
  UpstreamProxyInput,
} from "@/api/types"
import {
  DashboardSidebar,
  ViewTitle,
  type DashboardView,
} from "@/components/dashboard-sidebar"
import { DevicesView } from "@/components/devices-view"
import { LoginView } from "@/components/login-view"
import { NodeOrderView } from "@/components/node-order-view"
import { ProfilesView } from "@/components/profiles-view"
import { ProxiesView } from "@/components/proxies-view"
import { RequestLogsView } from "@/components/request-logs-view"
import { Alert, AlertDescription, AlertTitle } from "@/components/reui/alert"
import { SubscriptionsView } from "@/components/subscriptions-view"
import { SettingsView } from "@/components/settings-view"
import {
  SidebarInset,
  SidebarProvider,
  SidebarTrigger,
} from "@/components/ui/sidebar"
import { Skeleton } from "@/components/ui/skeleton"
import { Toaster } from "@/components/ui/sonner"
import { TooltipProvider } from "@/components/ui/tooltip"
import {
  DatabaseIcon,
  TriangleAlertIcon,
} from "lucide-react"
import { toast } from "sonner"

function errorMessage(reason: unknown) {
  return reason instanceof Error ? reason.message : "Неизвестная ошибка"
}

export default function App() {
  const [activeView, setActiveView] = useState<DashboardView>("subscriptions")
  const [session, setSession] = useState<AuthSession | null>(null)
  const [summary, setSummary] = useState<DashboardSummary | null>(null)
  const [subscriptions, setSubscriptions] = useState<Subscription[]>([])
  const [proxies, setProxies] = useState<UpstreamProxy[]>([])
  const [profiles, setProfiles] = useState<Profile[]>([])
  const [requestLogs, setRequestLogs] = useState<RequestLog[]>([])
  const [devices, setDevices] = useState<ClientDevice[]>([])
  const [relaySettings, setRelaySettings] = useState<RelaySettings | null>(null)
  const [selectedProfileId, setSelectedProfileId] = useState("")
  const [initialError, setInitialError] = useState("")
  const [subscriptionsError, setSubscriptionsError] = useState("")
  const [proxiesError, setProxiesError] = useState("")
  const [logsError, setLogsError] = useState("")
  const [devicesError, setDevicesError] = useState("")
  const [settingsError, setSettingsError] = useState("")
  const [loadingDashboard, setLoadingDashboard] = useState(false)
  const [loadingProxies, setLoadingProxies] = useState(false)
  const [loadingLogs, setLoadingLogs] = useState(false)
  const [loadingDevices, setLoadingDevices] = useState(false)
  const [loadingSettings, setLoadingSettings] = useState(false)

  const loadDashboard = useCallback(async () => {
    setLoadingDashboard(true)
    setSubscriptionsError("")
    try {
      const [nextSummary, nextSubscriptions, nextProfiles] = await Promise.all([
        api.dashboard(),
        api.subscriptions(),
        api.profiles(),
      ])
      setSummary(nextSummary)
      setSubscriptions(nextSubscriptions)
      setProfiles(nextProfiles)
      setSelectedProfileId((current) =>
        nextProfiles.some((profile) => profile.id === current)
          ? current
          : (nextProfiles[0]?.id ?? ""),
      )
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 401) {
        setCsrfToken(undefined)
        setSession({ authenticated: false, admin_configured: true })
      } else {
        setSubscriptionsError(errorMessage(reason))
      }
    } finally {
      setLoadingDashboard(false)
    }
  }, [])

  const loadProxies = useCallback(async () => {
    setLoadingProxies(true)
    setProxiesError("")
    try {
      setProxies(await api.proxies())
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 401) {
        setCsrfToken(undefined)
        setSession({ authenticated: false, admin_configured: true })
      } else {
        setProxiesError(errorMessage(reason))
      }
    } finally {
      setLoadingProxies(false)
    }
  }, [])

  const loadLogs = useCallback(async () => {
    setLoadingLogs(true)
    setLogsError("")
    try {
      const [nextLogs, nextSummary] = await Promise.all([
        api.requestLogs(),
        api.dashboard(),
      ])
      setRequestLogs(nextLogs)
      setSummary(nextSummary)
    } catch (reason) {
      setLogsError(errorMessage(reason))
    } finally {
      setLoadingLogs(false)
    }
  }, [])

  const loadDevices = useCallback(async () => {
    setLoadingDevices(true)
    setDevicesError("")
    try {
      const [nextDevices, nextSummary] = await Promise.all([
        api.devices(),
        api.dashboard(),
      ])
      setDevices(nextDevices)
      setSummary(nextSummary)
    } catch (reason) {
      setDevicesError(errorMessage(reason))
    } finally {
      setLoadingDevices(false)
    }
  }, [])

  const loadSettings = useCallback(async () => {
    setLoadingSettings(true)
    setSettingsError("")
    try {
      setRelaySettings(await api.settings())
    } catch (reason) {
      setSettingsError(errorMessage(reason))
    } finally {
      setLoadingSettings(false)
    }
  }, [])

  useEffect(() => {
    void api
      .session()
      .then((nextSession) => {
        setSession(nextSession)
        if (nextSession.authenticated) {
          setCsrfToken(nextSession.csrf_token)
          void loadDashboard()
          void loadProxies()
          void loadSettings()
        }
      })
      .catch((reason) => setInitialError(errorMessage(reason)))
  }, [loadDashboard, loadProxies, loadSettings])

  async function login(username: string, password: string) {
    const nextSession = await api.login(username, password)
    if (!nextSession.authenticated) throw new Error("Сервер не создал сессию")
    setCsrfToken(nextSession.csrf_token)
    setSession(nextSession)
    await Promise.all([loadDashboard(), loadProxies(), loadSettings()])
  }

  async function logout() {
    await api.logout()
    setCsrfToken(undefined)
    setSession({ authenticated: false, admin_configured: true })
    setActiveView("subscriptions")
    setSummary(null)
    setSubscriptions([])
    setProxies([])
    setProxiesError("")
    setProfiles([])
    setRequestLogs([])
    setDevices([])
    setRelaySettings(null)
  }

  async function createSubscription(input: SubscriptionInput) {
    await api.createSubscription(input)
    toast.success("Источник добавлен")
    await loadDashboard()
  }

  async function toggleSubscription(subscription: Subscription, enabled: boolean) {
    await api.updateSubscription(subscription.id, { enabled })
    toast.success(enabled ? "Источник включён" : "Источник выключен")
    await loadDashboard()
  }

  async function assignSubscriptionProxy(subscription: Subscription, proxyId: string | null) {
    await api.updateSubscription(subscription.id, { proxy_id: proxyId })
    toast.success(proxyId ? "Прокси назначен" : "Источник обновляется напрямую")
    await loadDashboard()
  }

  async function saveSubscriptionDevice(subscription: Subscription, value: DeviceSettings | null) {
    await api.updateSubscription(subscription.id, { device_settings: value })
    toast.success(value ? "Устройство сохранено" : "Используются общие параметры устройства")
    await loadDashboard()
  }

  async function createProxy(input: UpstreamProxyInput) {
    await api.createProxy(input)
    toast.success("Прокси добавлен")
    await loadProxies()
  }

  async function updateProxy(proxy: UpstreamProxy, input: Partial<UpstreamProxyInput>) {
    await api.updateProxy(proxy.id, input)
    toast.success("Прокси обновлён")
    await Promise.all([loadProxies(), loadDashboard()])
  }

  async function deleteProxy(proxy: UpstreamProxy) {
    await api.deleteProxy(proxy.id)
    toast.success("Прокси удалён")
    await Promise.all([loadProxies(), loadDashboard()])
  }

  async function syncSubscription(subscription: Subscription) {
    const result = await api.syncSubscription(subscription.id)
    toast.success(`Получено серверов: ${result.node_count}`)
    await loadDashboard()
  }

  async function deleteSubscription(subscription: Subscription) {
    await api.deleteSubscription(subscription.id)
    toast.success(`Источник «${subscription.name}» удалён`)
    await loadDashboard()
  }

  async function createProfile(input: ProfileInput) {
    await api.createProfile(input)
    toast.success("Профиль создан")
    await loadDashboard()
  }

  async function updateProfile(
    profile: Profile,
    input: ProfileUpdateInput,
  ): Promise<Profile> {
    const updated = await api.updateProfile(profile.id, input)
    setProfiles((current) =>
      current.map((item) => (item.id === updated.id ? updated : item)),
    )
    return updated
  }

  async function deleteProfile(profile: Profile) {
    await api.deleteProfile(profile.id)
    toast.success(`Профиль «${profile.name}» удалён`)
    await loadDashboard()
  }

  async function saveNodeOrder(profileId: string, orderedNodes: ProfileNode[]) {
    await api.updateNodeOrder(
      profileId,
      orderedNodes.map((node) => node.id),
    )
    toast.success("Порядок серверов сохранён")
  }

  async function updateRelaySettings(input: RelaySettingsInput) {
    const nextSettings = await api.updateSettings(input)
    setRelaySettings(nextSettings)
    if (input.default_device_settings) await loadDashboard()
    toast.success("Настройка сохранена")
  }

  function changeView(view: DashboardView) {
    window.scrollTo(0, 0)
    setActiveView(view)
    if (view === "logs") void loadLogs()
    if (view === "devices") void loadDevices()
    if (view === "settings") void loadSettings()
  }

  if (!session) {
    return (
      <main className="mx-auto flex min-h-svh max-w-6xl items-center px-4">
        {initialError ? (
          <Alert variant="destructive">
            <TriangleAlertIcon aria-hidden="true" />
            <AlertTitle>Дашборд недоступен</AlertTitle>
            <AlertDescription>{initialError}</AlertDescription>
          </Alert>
        ) : (
          <Skeleton className="mx-auto h-72 w-full max-w-md rounded-xl" />
        )}
      </main>
    )
  }

  if (!session.authenticated) {
    return <LoginView adminConfigured={session.admin_configured} onLogin={login} />
  }

  return (
    <TooltipProvider>
      <SidebarProvider>
        <DashboardSidebar
          activeView={activeView}
          proxiesCount={proxies.length}
          subscriptionsCount={subscriptions.length}
          profilesCount={profiles.length}
          nodesCount={summary?.nodes ?? 0}
          logsCount={summary?.request_logs ?? 0}
          devicesCount={summary?.devices ?? 0}
          username={session.username}
          onViewChange={changeView}
          onLogout={logout}
        />
        <SidebarInset className="min-w-0 overflow-x-hidden">
          <div className="mx-auto flex w-full max-w-7xl flex-1 flex-col gap-6 px-4 py-6 sm:px-6 sm:py-8">
            <div className="flex items-start gap-3">
              <SidebarTrigger
                type="button"
                className="mt-0.5 shrink-0"
                aria-label="Открыть или свернуть боковую панель"
              />
              <ViewTitle view={activeView} />
            </div>

            {summary?.persistent_storage === false && (
              <Alert variant="warning">
                <DatabaseIcon aria-hidden="true" />
                <AlertTitle>Используется временная база</AlertTitle>
                <AlertDescription>
                  Подключите DATABASE_URL от Neon, иначе изменения могут исчезнуть после пересоздания инстанса.
                </AlertDescription>
              </Alert>
            )}

            {activeView === "subscriptions" && (
              <SubscriptionsView
                subscriptions={subscriptions}
                defaultDeviceSettings={relaySettings?.default_device_settings ?? null}
                settingsError={settingsError}
                onSaveDevice={saveSubscriptionDevice}
                proxies={proxies}
                proxiesError={proxiesError}
                loading={loadingDashboard}
                error={subscriptionsError}
                onRetry={() => { void loadDashboard(); void loadSettings(); void loadProxies() }}
                onCreate={createSubscription}
                onToggle={toggleSubscription}
                onAssignProxy={assignSubscriptionProxy}
                onSync={syncSubscription}
                onDelete={deleteSubscription}
              />
            )}
            {activeView === "proxies" && (
              <ProxiesView
                proxies={proxies}
                subscriptions={subscriptions}
                loading={loadingProxies}
                error={proxiesError}
                onRetry={() => void loadProxies()}
                onCreate={createProxy}
                onUpdate={updateProxy}
                onDelete={deleteProxy}
              />
            )}
            {activeView === "profiles" && (
              <ProfilesView
                profiles={profiles}
                subscriptions={subscriptions}
                loading={loadingDashboard}
                error={subscriptionsError}
                onRetry={() => void loadDashboard()}
                onOrder={(id) => {
                  setSelectedProfileId(id)
                  changeView("order")
                }}
                onCreate={createProfile}
                onUpdate={updateProfile}
                onDelete={deleteProfile}
              />
            )}
            {activeView === "order" && (
              <NodeOrderView
                key={selectedProfileId}
                onLoad={api.profileNodes}
                profiles={profiles}
                selectedProfileId={selectedProfileId}
                onProfileChange={setSelectedProfileId}
                onSave={saveNodeOrder}
              />
            )}
            {activeView === "logs" && (
              <RequestLogsView
                logs={requestLogs}
                loading={loadingLogs}
                error={logsError}
                onRefresh={() => void loadLogs()}
              />
            )}
            {activeView === "devices" && (
              <DevicesView
                devices={devices}
                loading={loadingDevices}
                error={devicesError}
                onRefresh={() => void loadDevices()}
              />
            )}
            {activeView === "settings" && (
              <SettingsView
                settings={relaySettings}
                loading={loadingSettings}
                error={settingsError}
                onUpdate={updateRelaySettings}
              />
            )}
          </div>
        </SidebarInset>
      </SidebarProvider>
      <Toaster position="bottom-right" />
    </TooltipProvider>
  )
}
