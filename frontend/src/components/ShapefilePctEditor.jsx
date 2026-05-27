import { forwardRef, useImperativeHandle, useMemo, useState } from 'react'
import Select from 'react-select'

const ShapefilePctEditor = forwardRef(function ShapefilePctEditor(
    { value, context },
    ref,
) {
    const initial = (value || []).map(v => ({ value: v, label: v }))
    const [selected, setSelected] = useState(initial)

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

    const formatOptionLabel = (opt) => {
        const assignedElsewhere = assignedSet.has(opt.value) && !selectedSet.has(opt.value)
        return (
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span style={{ color: assignedElsewhere ? '#aaa' : undefined }}>{opt.label}</span>
                {assignedElsewhere && (
                    <span style={{ fontSize: 10, color: '#bbb', marginLeft: 8 }}>assigned</span>
                )}
            </div>
        )
    }

    useImperativeHandle(ref, () => ({
        getValue: () => selected.map(s => s.value),
        isCancelBeforeStart: () => false,
        isCancelAfterEnd: () => false,
    }))

    return (
        <div style={{ width: 320, zIndex: 9999, position: 'relative' }}>
            <Select
                isMulti
                autoFocus
                menuIsOpen
                value={selected}
                onChange={setSelected}
                options={options}
                formatOptionLabel={formatOptionLabel}
                menuPortalTarget={document.body}
                styles={{ menuPortal: base => ({ ...base, zIndex: 9999 }) }}
                classNames={{ menuPortal: () => 'ag-custom-component-popup' }}
            />
        </div>
    )
})

export default ShapefilePctEditor
