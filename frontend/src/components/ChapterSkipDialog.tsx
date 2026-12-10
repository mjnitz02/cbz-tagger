import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Dialog } from 'radix-ui'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { apiClient } from '@/lib/api-client'
import type { components } from '@/lib/api-schema'

const BUSY_MESSAGE = 'Scanner is busy. Please wait and try again.'

type ChapterState = components['schemas']['ChapterSummary']['state']

const STATE_LABELS: Record<ChapterState, string> = {
  on_disk: 'On disk',
  skipped: 'Skipped',
  missing: 'Missing',
}

interface ChapterSkipDialogProps {
  series: { entity_id: string; name: string } | null
  onOpenChange: (open: boolean) => void
  onStatusMessage: (message: string) => void
}

function setsAreEqual(a: Set<number>, b: Set<number>): boolean {
  if (a.size !== b.size) return false
  for (const value of a) {
    if (!b.has(value)) return false
  }
  return true
}

/** Lists a series' chapters as on disk, skipped or missing, and edits which ones are skipped. */
function ChapterSkipDialog({
  series,
  onOpenChange,
  onStatusMessage,
}: ChapterSkipDialogProps) {
  const entityId = series?.entity_id
  const queryClient = useQueryClient()
  const [search, setSearch] = useState('')
  // User edits, tagged with the seed they started from. A refetch produces a
  // new seed, which discards stale edits without an effect.
  const [edits, setEdits] = useState<{
    base: Set<number>
    working: Set<number>
  } | null>(null)

  const chaptersQuery = useQuery({
    queryKey: ['chapters', entityId],
    queryFn: async () => {
      const { data, error } = await apiClient.GET(
        '/api/scanner/series/{entity_id}/chapters',
        { params: { path: { entity_id: entityId! } } },
      )
      if (error) throw error
      return data
    },
    enabled: !!entityId,
  })

  const chapters = useMemo(
    () => chaptersQuery.data?.chapters ?? [],
    [chaptersQuery.data],
  )

  const seed = useMemo(
    () =>
      new Set(
        chapters.filter((c) => c.state === 'skipped').map((c) => c.number),
      ),
    [chapters],
  )
  const working = edits?.base === seed ? edits.working : seed

  function stateOf(chapter: (typeof chapters)[number]): ChapterState {
    if (chapter.state === 'on_disk') return 'on_disk'
    return working.has(chapter.number) ? 'skipped' : 'missing'
  }

  function updateWorking(change: (next: Set<number>) => void) {
    const next = new Set(working)
    change(next)
    setEdits({ base: seed, working: next })
  }

  function close() {
    setSearch('')
    setEdits(null)
    onOpenChange(false)
  }

  const filteredChapters = useMemo(() => {
    const term = search.toLowerCase().trim()
    if (term === '') return chapters
    return chapters.filter((c) => c.chapter_number.toLowerCase().includes(term))
  }, [chapters, search])

  const counts = { on_disk: 0, skipped: 0, missing: 0 }
  for (const chapter of chapters) counts[stateOf(chapter)] += 1

  const dirty = !setsAreEqual(working, seed)

  const setSkipped = useMutation({
    mutationFn: async () => {
      const { response } = await apiClient.PUT(
        '/api/scanner/series/{entity_id}/skipped',
        {
          params: { path: { entity_id: entityId! } },
          body: { skipped: [...working] },
        },
      )
      return response
    },
    onSuccess: (response) => {
      if (response.status === 409) {
        onStatusMessage(BUSY_MESSAGE)
        return
      }
      onStatusMessage(`Updated skipped chapters for ${series?.name}`)
      queryClient.invalidateQueries({ queryKey: ['chapters', entityId] })
      queryClient.invalidateQueries({ queryKey: ['series-state'] })
      close()
    },
  })

  function toggleChapter(number: number) {
    updateWorking((next) => {
      if (next.has(number)) {
        next.delete(number)
      } else {
        next.add(number)
      }
    })
  }

  function setFilteredSkipped(skip: boolean) {
    updateWorking((next) => {
      for (const c of filteredChapters) {
        if (c.state === 'on_disk') continue
        if (skip) next.add(c.number)
        else next.delete(c.number)
      }
    })
  }

  return (
    <Modal
      open={series !== null}
      onOpenChange={(open) => {
        if (!open) close()
      }}
      title={<>Chapters — {series?.name}</>}
      description={
        <>
          Missing chapters download on the next refresh. Check a chapter to skip
          it. Chapters on disk are never downloaded again.
        </>
      }
      className="max-w-md"
    >
      <div className="mt-4 flex items-center gap-2">
        <Input
          placeholder="Search chapters"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          className="flex-1"
        />
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => setFilteredSkipped(true)}
        >
          Skip all
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => setFilteredSkipped(false)}
        >
          Skip none
        </Button>
      </div>

      <p className="mt-2 text-xs text-muted-foreground">
        {counts.on_disk} on disk · {counts.skipped} skipped · {counts.missing}{' '}
        missing
      </p>

      {chaptersQuery.isLoading && (
        <p className="mt-4 text-sm text-muted-foreground">Loading...</p>
      )}
      {chaptersQuery.error && (
        <p className="mt-4 text-sm text-destructive">
          Failed to load chapters.
        </p>
      )}

      <div className="mt-2 max-h-72 flex-1 overflow-y-auto rounded-md border border-border">
        {filteredChapters.map((chapter) => {
          const state = stateOf(chapter)
          const onDisk = state === 'on_disk'
          return (
            <label
              key={chapter.number}
              className={`flex items-center gap-2 border-b border-border px-3 py-2 text-sm last:border-b-0 ${
                onDisk
                  ? 'text-muted-foreground'
                  : 'cursor-pointer hover:bg-muted/50'
              }`}
            >
              <input
                type="checkbox"
                aria-label={`Skip chapter ${chapter.chapter_number}`}
                checked={state === 'skipped'}
                disabled={onDisk}
                onChange={() => toggleChapter(chapter.number)}
              />
              <span className="flex-1">Chapter {chapter.chapter_number}</span>
              <span
                className={`text-xs ${state === 'missing' ? 'text-destructive' : 'text-muted-foreground'}`}
              >
                {STATE_LABELS[state]}
              </span>
            </label>
          )
        })}
        {!chaptersQuery.isLoading && filteredChapters.length === 0 && (
          <p className="px-3 py-2 text-sm text-muted-foreground">
            No chapters found.
          </p>
        )}
      </div>

      {setSkipped.isError && (
        <p className="mt-2 text-sm text-destructive">
          Failed to update skipped chapters.
        </p>
      )}

      <div className="mt-6 flex justify-end gap-2">
        <Dialog.Close asChild>
          <Button variant="outline">Cancel</Button>
        </Dialog.Close>
        <Button
          disabled={!dirty || setSkipped.isPending}
          onClick={() => setSkipped.mutate()}
        >
          Save
        </Button>
      </div>
    </Modal>
  )
}

export default ChapterSkipDialog
