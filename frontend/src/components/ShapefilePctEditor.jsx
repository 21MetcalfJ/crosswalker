// frontend/src/components/ShapefilePctEditor.jsx
import { forwardRef, useCallback, useImperativeHandle, useMemo, useRef, useState } from 'react'
import Select, { components } from 'react-select'

// Custom MenuList that has tabIndex so AG Grid's focusout handler
// doesn't kill the editor (AG Grid checks getTabIndex on relatedTarget
// and immediately stops editing if it returns null — before it ever
// checks for popup classes).
function TabbableMenuList(props) {
  return (
    <div tabIndex={-1}>
      <components.MenuList {...props} />
    </div>
  )
}

const ShapefilePctEditor = forwardRef(function ShapefilePctEditor(
  { value, context },
  ref,
) {
  const initial = (value || []).map(v => ({ value: v, label: v }))
  const [selected, setSelected] = useState(initial)
  // Ref tracks the latest selection synchronously so getValue() never
  // returns stale data (React 18 batches state updates but AG Grid
  // calls getValue() synchronously when the editor closes).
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
    <div style={{ width: 320, zIndex: 9999, position: 'relative' }}>
      <Select
        isMulti
        autoFocus
        menuIsOpen
        value={selected}
        onChange={handleChange}
        options={options}
        formatOptionLabel={formatOptionLabel}
        components={{ MenuList: TabbableMenuList }}
        menuPortalTarget={document.body}
        styles={{ menuPortal: base => ({ ...base, zIndex: 9999 }) }}
      />
    </div>
  )
})

export default ShapefilePctEditor
