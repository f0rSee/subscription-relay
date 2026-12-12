import { useEffect, useState } from "react"
import type { Profile, ProfileNode } from "@/api/types"
import { Alert, AlertDescription, AlertTitle } from "@/components/reui/alert"
import { Badge } from "@/components/reui/badge"
import {
  Frame,
  FrameDescription,
  FrameHeader,
  FramePanel,
} from "@/components/reui/frame"
import {
  Sortable,
  SortableItem,
  SortableItemHandle,
} from "@/components/reui/sortable"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { GripVerticalIcon, ServerIcon, TriangleAlertIcon } from "lucide-react"

interface NodeOrderViewProps {
  profiles: Profile[]
  selectedProfileId: string
  onProfileChange: (id: string) => void
  onLoad: (id: string) => Promise<ProfileNode[]>
  onSave: (profileId: string, nodes: ProfileNode[]) => Promise<void>
}

export function NodeOrderView({
  profiles,
  selectedProfileId,
  onProfileChange,
  onLoad,
  onSave,
}: NodeOrderViewProps) {
  const [nodes, setNodes] = useState<ProfileNode[]>([])
  const [loading, setLoading] = useState(Boolean(selectedProfileId))
  const [error, setError] = useState("")

  useEffect(() => {
    if (!selectedProfileId) return
    let current = true
    void onLoad(selectedProfileId)
      .then((result) => {
        if (current) setNodes(result)
      })
      .catch((reason) => {
        if (current) setError(reason instanceof Error ? reason.message : "Ошибка загрузки")
      })
      .finally(() => {
        if (current) setLoading(false)
      })
    return () => { current = false }
  }, [selectedProfileId, onLoad])

  const [saveError, setSaveError] = useState("")
  const [saving, setSaving] = useState(false)

  const groups: Array<{ id: string; name: string; nodes: ProfileNode[] }> = []
  const groupsById = new Map<string, (typeof groups)[number]>()
  for (const node of nodes) {
    const group = groupsById.get(node.subscription_id)
    if (group) {
      group.nodes.push(node)
    } else {
      const nextGroup = {
        id: node.subscription_id,
        name: node.subscription_name,
        nodes: [node],
      }
      groups.push(nextGroup)
      groupsById.set(node.subscription_id, nextGroup)
    }
  }

  function replaceGroup(sourceId: string, value: ProfileNode[]) {
    let sourceIndex = 0
    return nodes.map((node) =>
      node.subscription_id === sourceId ? value[sourceIndex++] : node,
    )
  }

  function changeGroup(sourceId: string, value: ProfileNode[]) {
    setNodes(replaceGroup(sourceId, value))
  }

  async function commitOrder(
    sourceId: string,
    value: ProfileNode[],
    previousValue: ProfileNode[],
  ) {
    const nextNodes = replaceGroup(sourceId, value)
    const previousNodes = replaceGroup(sourceId, previousValue)
    setSaving(true)
    setSaveError("")
    try {
      await onSave(selectedProfileId, nextNodes)
    } catch (reason) {
      setNodes(previousNodes)
      setSaveError(reason instanceof Error ? reason.message : "Не удалось сохранить порядок")
    } finally {
      setSaving(false)
    }
  }

  return (
    <Frame spacing="sm">
      <FrameHeader className="flex-row flex-wrap items-center justify-between gap-4">
        <FrameDescription>Перетаскивайте серверы внутри источника. Порядок сохраняется сразу.</FrameDescription>
        <div className="flex items-center gap-2">
          {saving && <span className="text-xs text-muted-foreground">Сохраняю…</span>}
          <Select disabled={saving} value={selectedProfileId} onValueChange={(value) => value && onProfileChange(value)}>
            <SelectTrigger className="w-52" aria-label="Выберите профиль">
              <SelectValue placeholder="Выберите профиль">
                {profiles.find((profile) => profile.id === selectedProfileId)?.name}
              </SelectValue>
            </SelectTrigger>
            <SelectContent>
              {profiles.map((profile) => (
                <SelectItem key={profile.id} value={profile.id}>
                  {profile.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </FrameHeader>
      {(error || saveError) && (
        <Alert variant="destructive" role="status">
          <TriangleAlertIcon aria-hidden="true" />
          <AlertTitle>{saveError ? "Порядок не сохранён" : "Не удалось загрузить серверы"}</AlertTitle>
          <AlertDescription>{saveError || error}</AlertDescription>
        </Alert>
      )}
      {loading ? (
        <div className="grid gap-1">
          {Array.from({ length: 6 }).map((_, index) => (
            <Skeleton key={index} className="h-14 w-full rounded-lg" />
          ))}
        </div>
      ) : error ? null : nodes.length ? (
        <div className="grid gap-5">
          {groups.map((group, groupIndex) => (
            <section key={group.id} className="grid gap-2">
              <div className="flex items-center justify-between gap-3 px-1">
                <div className="min-w-0">
                  <p className="truncate text-sm font-medium">
                    {groupIndex + 1}. {group.name}
                  </p>
                </div>
                <Badge variant="outline" size="sm">
                  {group.nodes.length}
                </Badge>
              </div>
              <Sortable
                value={group.nodes}
                onValueChange={(value) => changeGroup(group.id, value)}
                onValueCommit={(value, meta) =>
                  void commitOrder(group.id, value, meta.previousValue)
                }
                getItemValue={(node) => node.id}
                strategy="vertical"
                className="grid gap-1"
              >
                {group.nodes.map((node, index) => (
                  <SortableItem key={node.id} value={node.id} disabled={saving}>
                    <FramePanel className="p-0!">
                      <div className="group flex items-center gap-3 px-3 py-2.5">
                        <SortableItemHandle
                          className="text-muted-foreground hover:text-foreground"
                          aria-label={`Переместить ${node.name}`}
                        >
                          <GripVerticalIcon className="size-4" aria-hidden="true" />
                        </SortableItemHandle>
                        <span className="w-7 text-right text-xs tabular-nums text-muted-foreground">
                          {index + 1}
                        </span>
                        <div className="flex size-8 shrink-0 items-center justify-center rounded-md bg-muted">
                          <ServerIcon className="size-4 text-muted-foreground" aria-hidden="true" />
                        </div>
                        <div className="min-w-0 flex-1">
                          <p className="truncate text-sm font-medium">{node.name}</p>
                          <p className="truncate text-xs text-muted-foreground">
                            {node.host ?? "Хост не указан"}
                          </p>
                        </div>
                        <Badge variant="outline" size="sm">
                          {node.protocol.toUpperCase()}
                        </Badge>
                        {node.duplicate && (
                          <Badge variant="warning-light" size="sm">
                            Дубликат
                          </Badge>
                        )}
                      </div>
                    </FramePanel>
                  </SortableItem>
                ))}
              </Sortable>
            </section>
          ))}
        </div>
      ) : (
        <FramePanel>
          <p className="py-10 text-center text-sm text-muted-foreground">
            В этом профиле пока нет серверов. Синхронизируйте его источники.
          </p>
        </FramePanel>
      )}
    </Frame>
  )
}
