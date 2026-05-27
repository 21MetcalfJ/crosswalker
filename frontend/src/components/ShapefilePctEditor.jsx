// frontend/src/components/ShapefilePctEditor.jsx
import { forwardRef, useCallback, useImperativeHandle, useMemo, useRef, useState } from 'react'
import Select from 'react-select'

const ShapefilePctEditor = forwardRef(function ShapefilePctEditor(
  { value, context },
  ref,
) {
  const initial = (value || []).map(v => ({ value: v, label: v }))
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

  const options = useMemo(() => {
    const all = context.allShapefilePcts || []
    const assigned = new Set(context.assignedShapefilePcts || [])
    const currentSelected = new Set(selected.map(s => s.value))
    const orphans = all.filter(p => !assigned.has(p) || currentSelected.has(p))
      .sort((a, b) => a.localeCompare(b))
    const rest = all.filter(p => assigned.has(p) && !currentSelected.has(p))
      .sort((a, b) => a.localeCompare(b))
    return [...orphans, ...rest].map(p => ({ value: p, label: p }))
  }, [context.allShapefilePcts, context.assignedShapefilePcts, selected])

  const handleChange = useCallback((newSelected) => {
    const val = newSelected || []
    selectedRef.current = val
    setSelected(val)
  }, [])

  const formatOptionLabel = useCallback((opt) => {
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

  useImperativeHandle(ref, () => ({
    getValue:            () => selectedRef.current.map(s => s.value),
    isCancelBeforeStart: () => false,
    isCancelAfterEnd:    () => false,
  }))

  return (
    <div
      className="ag-custom-component-popup"
      tabIndex={-1}
      style={{ width: 320, position: 'relative' }}
    >
      <Select
        isMulti
        autoFocus
        menuIsOpen
        menuPlacement="auto"
        value={selected}
        onChange={handleChange}
        options={options}
        formatOptionLabel={formatOptionLabel}
        styles={{
          menuList: base => ({ ...base, maxHeight: 250 }),
        }}
      />
    </div>
  )
})

export default ShapefilePctEditor
