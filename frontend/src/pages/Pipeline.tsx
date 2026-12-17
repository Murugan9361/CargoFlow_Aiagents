import {
  DndContext,
  DragOverlay,
  KeyboardSensor,
  MouseSensor,
  TouchSensor,
  useDraggable,
  useDroppable,
  useSensor,
  useSensors,
  type Announcements,
  type CollisionDetection,
  type DragEndEvent,
  type KeyboardCoordinateGetter,
} from '@dnd-kit/core'
import { useState } from 'react'
import { Link } from 'react-router'
import { useLeads, useMoveLead } from '../api/queries'
import { STAGES, type Lead, type StageId } from '../api/types'
import { PageHead } from '../components/PageHead'
import { ScorePill } from '../components/ScorePill'
import { Empty, ErrorState, Loading } from '../components/States'
import { drag } from '../design/tokens'
import { groupByStage, isStage } from '../lib/kanban'

/** The column under the pointer, or under the card's centre when dragging by keyboard. */
const columnAt: CollisionDetection = ({
  droppableContainers,
  droppableRects,
  pointerCoordinates,
  collisionRect,
}) => {
  const x = pointerCoordinates?.x ?? collisionRect.left + collisionRect.width / 2
  for (const container of droppableContainers) {
    const rect = droppableRects.get(container.id)
    if (rect && x >= rect.left && x <= rect.right) return [{ id: container.id }]
  }
  return []
}

/** Left and right arrows move the card one whole column. */
const byColumn: KeyboardCoordinateGetter = (event, { currentCoordinates, context }) => {
  const step = event.code === 'ArrowRight' ? 1 : event.code === 'ArrowLeft' ? -1 : 0
  if (!step) return undefined
  event.preventDefault()
  const rects = STAGES.map((s) => context.droppableRects.get(s.id))
  const at = STAGES.findIndex((s) => s.id === context.over?.id)
  const from = rects[at]
  const to = rects[at + step]
  if (!from || !to) return currentCoordinates
  return { x: currentCoordinates.x + to.left - from.left, y: currentCoordinates.y }
}

const label = (id: unknown) => STAGES.find((s) => s.id === id)?.label ?? 'no column'

function CardBody({ lead }: { lead: Lead }) {
  return (
    <>
      <span className="mut">
        {lead.type} · {lead.city}
      </span>
      <div className="pills">
        <ScorePill score={lead.score} />
        {lead.movedManually && <span className="pill warn">Moved manually</span>}
      </div>
      <span className="mut">{lead.owner ?? 'Unassigned'}</span>
    </>
  )
}

function LeadCard({ lead }: { lead: Lead }) {
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, isDragging } = useDraggable({
    id: lead.id,
  })
  return (
    <article ref={setNodeRef} className={isDragging ? 'lcard ghosted' : 'lcard'} data-lead={lead.company}>
      <div className="top">
        <Link to={`/leads/${lead.id}`}>{lead.company}</Link>
        <button
          ref={setActivatorNodeRef}
          className="handle"
          {...attributes}
          {...listeners}
          aria-label={`Move ${lead.company}`}
        >
          <span aria-hidden="true">⠿</span>
        </button>
      </div>
      <CardBody lead={lead} />
    </article>
  )
}

function Column({ id, title, leads }: { id: StageId; title: string; leads: Lead[] }) {
  const { setNodeRef, isOver } = useDroppable({ id })
  return (
    <section
      ref={setNodeRef}
      className={isOver ? 'column over' : 'column'}
      data-stage={id}
      aria-label={title}
    >
      <header>
        {title}
        <span className="pill">{leads.length}</span>
      </header>
      {leads.map((lead) => (
        <LeadCard key={lead.id} lead={lead} />
      ))}
      {!leads.length && <span className="small mut">No leads here.</span>}
    </section>
  )
}

export function Pipeline() {
  const query = useLeads()
  const move = useMoveLead()
  const [activeId, setActiveId] = useState<string | null>(null)
  const sensors = useSensors(
    useSensor(MouseSensor, { activationConstraint: { distance: drag.pointerDistance } }),
    useSensor(TouchSensor, {
      activationConstraint: { delay: drag.touchDelayMs, tolerance: drag.touchTolerance },
    }),
    useSensor(KeyboardSensor, { coordinateGetter: byColumn }),
  )
  const leads = query.data ?? []
  const groups = groupByStage(leads)
  const active = leads.find((l) => l.id === activeId)
  const company = (id: unknown) => leads.find((l) => l.id === id)?.company ?? 'lead'

  const announcements: Announcements = {
    onDragStart: ({ active }) => `Picked up ${company(active.id)}.`,
    onDragOver: ({ active, over }) => `${company(active.id)} is over ${label(over?.id)}.`,
    onDragEnd: ({ active, over }) => `${company(active.id)} was dropped in ${label(over?.id)}.`,
    onDragCancel: ({ active }) => `Move cancelled. ${company(active.id)} was not moved.`,
  }

  function onDragEnd(event: DragEndEvent) {
    setActiveId(null)
    const to = event.over?.id
    if (isStage(to)) move.mutate({ id: String(event.active.id), to })
  }

  return (
    <>
      <PageHead
        title="Pipeline"
        subtitle="Drag a lead by its handle, or focus the handle and use Space and the arrow keys. Moving a lead doesn’t change its score."
      />
      {move.isError && (
        <div className="banner" role="alert">
          {move.error.message}
        </div>
      )}
      {query.isPending ? (
        <Loading />
      ) : query.isError ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : !leads.length ? (
        <Empty>No leads in the pipeline yet.</Empty>
      ) : (
        <DndContext
          sensors={sensors}
          collisionDetection={columnAt}
          accessibility={{ announcements }}
          onDragStart={(e) => setActiveId(String(e.active.id))}
          onDragCancel={() => setActiveId(null)}
          onDragEnd={onDragEnd}
        >
          <div className="board">
            {STAGES.map((s) => (
              <Column key={s.id} id={s.id} title={s.label} leads={groups[s.id]} />
            ))}
          </div>
          <DragOverlay dropAnimation={null}>
            {active && (
              <article className="lcard lifted">
                <div className="top">
                  <b>{active.company}</b>
                </div>
                <CardBody lead={active} />
              </article>
            )}
          </DragOverlay>
        </DndContext>
      )}
    </>
  )
}
