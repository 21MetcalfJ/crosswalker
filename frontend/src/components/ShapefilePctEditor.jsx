// frontend/src/components/ShapefilePctEditor.jsx
import { forwardRef, useCallback, useImperativeHandle, useMemo, useRef, useState } from 'react'
import Select, { components } from 'react-select'

const ShapefilePctEditor = forwardRef(function ShapefilePctEditor(
  { value, context },
  ref,
) {
  const uid = context.pctToUid
  // uid values are arrays (many UIDs can share one PCT for shared polling
  // sites) — join so every code shows, not just one.
  const lbl = (v) => {
    const c = uid && uid[v]
    if (Array.isArray(c) && c.length) return c.join(' / ')
    if (typeof c === 'string' && c) return c
    return v
  }
  const initial = (value || []).map(v => ({ value: v, label: lbl(v) }))
  const [selected, setSelected] = useState(initial)
  const selectedRef = useRef(initial)

  const assignedSet = useMemo(
    () => new Set(context.assignedShapefilePcts || []),
    [context.assignedShapefilePcts],
  )
  const selectedSet = useMemo(
    () => new Set(selected.map(s => s.value)),
    [selected],
  )

  const orphanOptions = useMemo(() => {
    const all = context.allShapefilePcts || []
    const assigned = new Set(context.assignedShapefilePcts || [])
    const currentSelected = new Set(selected.map(s => s.value))
    return all.filter(p => !assigned.has(p) && !currentSelected.has(p))
  }, [context.allShapefilePcts, context.assignedShapefilePcts, selected])

  const options = useMemo(() => {
    const all = context.allShapefilePcts || []
    const assigned = new Set(context.assignedShapefilePcts || [])
    const currentSelected = new Set(selected.map(s => s.value))
    const orphans = all.filter(p => !assigned.has(p) || currentSelected.has(p))
      .sort((a, b) => lbl(a).localeCompare(lbl(b)))
    const rest = all.filter(p => assigned.has(p) && !currentSelected.has(p))
      .sort((a, b) => lbl(a).localeCompare(lbl(b)))
    return [...orphans, ...rest].map(p => ({ value: p, label: lbl(p) }))
  }, [context.allShapefilePcts, context.assignedShapefilePcts, selected])

  const handleChange = useCallback((newSelected) => {
    const val = newSelected || []
    selectedRef.current = val
    setSelected(val)
  }, [])

  const handleSelectAllUnassigned = useCallback(() => {
    const currentSelected = new Set(selected.map(s => s.value))
    const newItems = orphanOptions
      .filter(p => !currentSelected.has(p))
      .map(p => ({ value: p, label: lbl(p) }))
    const merged = [...selected, ...newItems]
    selectedRef.current = merged
    setSelected(merged)
  }, [selected, orphanOptions])

  const handleClearAll = useCallback(() => {
    selectedRef.current = []
    setSelected([])
  }, [])

  const formatOptionLabel = useCallback((opt, { context: ctx }) => {
    if (ctx === 'value') return opt.label
    const assignedElsewhere = assignedSet.has(opt.value) && !selectedSet.has(opt.value)
    return (
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <span style={{ color: assignedElsewhere ? '#aaa' : undefined }}>{opt.label}</span>
        {assignedElsewhere && (
          <span style={{ fontSize: 10, color: '#bbb', marginLeft: 8 }}>assigned</span>
        )}
      </div>
    )
  }, [assignedSet, selectedSet])

  const ValueContainer = useCallback(({ children, ...props }) => (
    <components.ValueContainer {...props}>
      <div style={{ maxHeight: 90, overflowY: 'auto', display: 'flex', flexWrap: 'wrap', gap: 2, flex: 1 }}>
        {Array.isArray(children) ? children[0] : null}
      </div>
      {Array.isArray(children) ? children[1] : children}
    </components.ValueContainer>
  ), [])

  useImperativeHandle(ref, () => ({
    getValue:            () => selectedRef.current.map(s => s.value),
    isCancelBeforeStart: () => false,
    isCancelAfterEnd:    () => false,
  }))

  return (
    <div
      className="ag-custom-component-popup"
      tabIndex={-1}
      style={{ width: 360, position: 'relative' }}
    >
      <div style={{ display: 'flex', gap: 6, padding: '6px 6px 4px', background: '#f8f8f8', borderBottom: '1px solid #e0e0e0' }}>
        <button
          onMouseDown={e => { e.preventDefault(); e.stopPropagation(); handleSelectAllUnassigned() }}
          disabled={orphanOptions.length === 0}
          style={{
            flex: 1, padding: '4px 8px', fontSize: 11, fontWeight: 600,
            border: '1px solid #ccc', borderRadius: 3, cursor: orphanOptions.length ? 'pointer' : 'default',
            background: orphanOptions.length ? '#fff' : '#f0f0f0',
            color: orphanOptions.length ? '#1565c0' : '#aaa',
          }}
        >
          + All unassigned ({orphanOptions.length})
        </button>
        <button
          onMouseDown={e => { e.preventDefault(); e.stopPropagation(); handleClearAll() }}
          disabled={selected.length === 0}
          style={{
            padding: '4px 8px', fontSize: 11, fontWeight: 600,
            border: '1px solid #ccc', borderRadius: 3, cursor: selected.length ? 'pointer' : 'default',
            background: selected.length ? '#fff' : '#f0f0f0',
            color: selected.length ? '#c62828' : '#aaa',
          }}
        >
          Clear
        </button>
      </div>
      <Select
        isMulti
        autoFocus
        menuIsOpen
        menuPlacement="auto"
        value={selected}
        onChange={handleChange}
        options={options}
        formatOptionLabel={formatOptionLabel}
        components={{ ValueContainer }}
        styles={{
          valueContainer: base => ({ ...base, padding: '4px 8px' }),
          multiValue: base => ({ ...base, margin: '1px 2px', fontSize: 12 }),
          menuList: base => ({ ...base, maxHeight: 250 }),
        }}
      />
      {selected.length > 3 && (
        <div style={{ padding: '3px 8px', fontSize: 11, color: '#666', background: '#f8f8f8', borderTop: '1px solid #e0e0e0' }}>
          {selected.length} PCTs selected
        </div>
      )}
    </div>
  )
})

export default ShapefilePctEditor
