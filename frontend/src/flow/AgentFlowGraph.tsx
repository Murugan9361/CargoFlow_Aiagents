import { Link } from 'react-router'
import { FLOW, outgoing, type FlowEdge, type FlowNode } from './flow'

const toPath = (e: FlowEdge) => 'M' + e.points.map(([x, y]) => `${x} ${y}`).join(' L')

function Node({ node, selected }: { node: FlowNode; selected: boolean }) {
  const body = (
    <g className={`fnode fnode-${node.kind}${selected ? ' selected' : ''}`}>
      <rect x={node.x} y={node.y} width={node.w} height={node.h} rx={10} />
      <text className="ftitle" x={node.x + node.w / 2} y={node.y + node.h / 2 - 4} textAnchor="middle">
        {node.n ? `${node.n}. ${node.name}` : node.name}
      </text>
      <text className="fsub" x={node.x + node.w / 2} y={node.y + node.h / 2 + 16} textAnchor="middle">
        {node.tools}
      </text>
    </g>
  )
  return node.kind === 'agent' || node.kind === 'reader' ? (
    <Link to={`/agents/${node.id}`} aria-label={`Open ${node.name}`}>
      {body}
    </Link>
  ) : (
    body
  )
}

/** The flow drawn from agent_flow.json. `selected` highlights one agent and the arrows leaving it. */
export function AgentFlowGraph({ selected }: { selected?: string }) {
  const active = selected ? outgoing(selected) : []
  return (
    <svg
      className="flowsvg"
      viewBox={`100 0 ${FLOW.canvas.width - 100} ${FLOW.canvas.height}`}
      role="img"
      aria-label={FLOW.title}
    >
      <defs>
        <marker
          id="farrow"
          viewBox="0 0 10 10"
          refX="9"
          refY="5"
          markerWidth="8"
          markerHeight="8"
          orient="auto"
        >
          <path d="M0 0 L10 5 L0 10 z" className="farrowhead" />
        </marker>
      </defs>
      {FLOW.edges.map((e) => (
        <g key={`${e.from}-${e.to}`} className={active.includes(e) ? 'fedge on' : 'fedge'}>
          <path
            d={toPath(e)}
            className={
              e.kind === 'escalation'
                ? 'fline escalation'
                : e.mode === 'needs_approval'
                  ? 'fline approval'
                  : 'fline'
            }
            markerEnd="url(#farrow)"
          />
          {e.label && e.at && (
            <text className="flabel" x={e.at[0]} y={e.at[1]}>
              {e.label}
            </text>
          )}
        </g>
      ))}
      {FLOW.nodes.map((n) => (
        <Node key={n.id} node={n} selected={n.id === selected} />
      ))}
    </svg>
  )
}
