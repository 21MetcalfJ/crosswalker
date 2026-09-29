import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AgGridReact } from 'ag-grid-react'
import 'ag-grid-community/styles/ag-grid.css'
import 'ag-grid-community/styles/ag-theme-alpine.css'
import ShapefilePctEditor from '../components/ShapefilePctEditor.jsx'
import { getCounty, saveCounty, finalizeCounty } from '../api.js'

const METHOD_BG = {
    exact_uid: '#d4edda', exact_pct: '#d4edda',
    normalized_uid: '#d4edda', normalized_pct: '#d4edda',
    numeric_id: '#d4edda',
    fuzzy_uid: '#fff3cd', fuzzy_pct: '#fff3cd',
    none: '#f8d7da',
}

function effectivePcts(row) {
    const eff = row.override || row.pct_matched
    if (!eff) return []
    return eff.split('|').map(s => s.trim()).filter(Boolean)
}

function rowBackground(row) {
    if (row.absentee) return '#e3f2fd'
    if (row.skip) return '#f5f5f5'
    if (effectivePcts(row).length === 0) return '#f8d7da'
    if (['fuzzy_uid', 'fuzzy_pct'].includes(row.match_method) && !row.override) return '#fff3cd'
    return undefined
}

function isExcluded(row) {
    return row.skip || row.absentee
}

function titleCase(s) {
    if (!s) return ''
    return s.replace(/\w\S*/g, t => t.charAt(0).toUpperCase() + t.slice(1).toLowerCase())
}

export default function CountyEditorPage({ county, useUidDisplay, onBack }) {
    const gridRef = useRef(null)
    const [rowData, setRowData] = useState([])
    const [liveRows, setLiveRows] = useState([])
    const [shapefilePcts, setShapefilePcts] = useState([])
    const [loading, setLoading] = useState(true)
    const [saving, setSaving] = useState(false)
    const [dirty, setDirty] = useState(false)
    const [error, setError] = useState(null)
    const [saveOk, setSaveOk] = useState(false)
    const [pctToUid, setPctToUid] = useState(null)
    const [orphanOpen, setOrphanOpen] = useState(false)

    useEffect(() => {
        getCounty(county)
            .then(data => {
                const rows = data.rows.map(r => ({
                    ...r,
                    absentee: r.absentee ?? false,
                }))
                setRowData(rows)
                setLiveRows(rows)
                setShapefilePcts(data.shapefile_pcts ?? [])
                if (useUidDisplay && data.pct_to_uid) setPctToUid(data.pct_to_uid)
            })
            .catch(err => setError(err.message))
            .finally(() => setLoading(false))
    }, [county])

    const orphanPcts = useMemo(() => {
        const claimed = new Set()
        liveRows.forEach(r => {
            if (!isExcluded(r)) effectivePcts(r).forEach(p => claimed.add(p))
        })
        return shapefilePcts.filter(p => !claimed.has(p))
    }, [liveRows, shapefilePcts])

    const assignedShapefilePcts = useMemo(() => {
        const assigned = new Set()
        liveRows.forEach(r => {
            if (!isExcluded(r)) effectivePcts(r).forEach(pct => assigned.add(pct))
        })
        return [...assigned]
    }, [liveRows])

    const sharedPcts = useMemo(() => {
        const counts = new Map()
        liveRows.forEach(r => {
            if (!isExcluded(r)) effectivePcts(r).forEach(p => counts.set(p, (counts.get(p) ?? 0) + 1))
        })
        return new Set([...counts.entries()].filter(([, n]) => n > 1).map(([p]) => p))
    }, [liveRows])

    const displayLabel = useCallback((pct) => {
        // pctToUid values are arrays: shared polling sites can carry two UID
        // codes for the same PCT. Join with " / " so the QC surface shows
        // every code instead of silently keeping just one.
        const codes = pctToUid && pctToUid[pct]
        if (Array.isArray(codes) && codes.length) return codes.join(' / ')
        if (typeof codes === 'string' && codes) return codes  // legacy shape
        return pct
    }, [pctToUid])

    const context = useMemo(
        () => ({ allShapefilePcts: shapefilePcts, assignedShapefilePcts, sharedPcts, pctToUid }),
        [shapefilePcts, assignedShapefilePcts, sharedPcts, pctToUid],
    )

    const colDefs = useMemo(() => [
        {
            field: 'precinct_sos', headerName: 'Reporting Precinct', flex: 1.5, editable: false,
            cellStyle: p => ({ color: isExcluded(p.data) ? '#aaa' : undefined }),
        },
        {
            colId: 'shapefile_pcts', headerName: 'Shapefile Pct(s)', flex: 1.5,
            editable: true,
            cellEditor: ShapefilePctEditor, cellEditorPopup: true,
            valueGetter: p => effectivePcts(p.data),
            valueSetter: p => {
                const pcts = p.newValue || []
                p.data.override = pcts.length ? pcts.join('|') : null
                // Auto-clear skip/absentee when user assigns shapefile PCTs
                if (pcts.length > 0 && isExcluded(p.data)) {
                    p.data.skip = false
                    p.data.absentee = false
                }
                return true
            },
            cellRenderer: p => {
                const pcts = p.value || []
                const uid = p.context?.pctToUid
                const labelOf = (pct) => {
                    const c = uid && uid[pct]
                    if (Array.isArray(c) && c.length) return c.join(' / ')
                    if (typeof c === 'string' && c) return c
                    return pct
                }
                const labeled = pcts.map(labelOf)
                const isShared = pcts.some(pct => p.context?.sharedPcts?.has(pct))
                const MAX_SHOW = 3
                const display = labeled.length <= MAX_SHOW
                    ? labeled.join(', ')
                    : labeled.slice(0, MAX_SHOW).join(', ') + ` +${labeled.length - MAX_SHOW} more`
                return (
                    <span title={labeled.join(', ')}>
                        {display}
                        {pcts.length > MAX_SHOW && (
                            <span style={{
                                marginLeft: 6, fontSize: 10, fontWeight: 600, color: '#555',
                                background: '#e8e8e8', borderRadius: 3, padding: '1px 5px',
                                verticalAlign: 'middle',
                            }}>
                                {pcts.length}
                            </span>
                        )}
                        {isShared && (
                            <span title="Shared PCT" style={{
                                marginLeft: 6, fontSize: 10, fontWeight: 600, color: '#7b4f00',
                                background: '#fff3cd', border: '1px solid #ffe082',
                                borderRadius: 3, padding: '1px 5px', verticalAlign: 'middle',
                            }}>
                                shared
                            </span>
                        )}
                    </span>
                )
            },
            cellStyle: p => {
                if (isExcluded(p.data)) return { background: p.data.absentee ? '#e3f2fd' : '#f5f5f5', color: '#aaa' }
                return { background: (p.value || []).length === 0 ? '#f8d7da' : '#e8f5e9' }
            },
        },
        {
            field: 'match_method', headerName: 'Method', flex: 0.8, editable: false,
            cellStyle: p => ({
                backgroundColor: isExcluded(p.data) ? undefined : (METHOD_BG[p.value] || '#fff'),
                color: isExcluded(p.data) ? '#aaa' : undefined,
            }),
        },
        {
            field: 'confidence', headerName: 'Conf.', flex: 0.5, editable: false,
            cellStyle: p => ({ color: isExcluded(p.data) ? '#aaa' : undefined }),
        },
        {
            colId: 'disposition', headerName: 'Mode', flex: 0.7, editable: true,
            cellEditor: 'agSelectCellEditor',
            cellEditorParams: { values: ['match', 'skip', 'absentee'] },
            valueGetter: p => {
                if (p.data.absentee) return 'absentee'
                if (p.data.skip) return 'skip'
                return 'match'
            },
            valueSetter: p => {
                p.data.skip = p.newValue === 'skip'
                p.data.absentee = p.newValue === 'absentee'
                return true
            },
            cellStyle: p => {
                const v = p.value
                if (v === 'skip') return { background: '#f5f5f5', color: '#999', fontSize: 12 }
                if (v === 'absentee') return { background: '#e3f2fd', color: '#1565c0', fontSize: 12 }
                return { fontSize: 12 }
            },
        },
    ], [])

    const defaultColDef = useMemo(() => ({
        resizable: true, sortable: false, suppressMovable: true,
    }), [])

    const getRowStyle = useCallback(p => ({
        background: rowBackground(p.data),
        opacity: isExcluded(p.data) ? 0.65 : 1,
    }), [])

    const onCellValueChanged = useCallback(() => {
        setDirty(true)
        setSaveOk(false)
        const rows = []
        gridRef.current?.api?.forEachNode(n => rows.push(n.data))
        setLiveRows(rows)
        gridRef.current?.api?.refreshCells({ force: true })
    }, [])

    // Copy handler
    useEffect(() => {
        function handleCopy(e) {
            const api = gridRef.current?.api
            if (!api) return
            const focused = api.getFocusedCell()
            if (!focused) return
            if (['INPUT', 'TEXTAREA'].includes(document.activeElement?.tagName)) return
            const rowNode = api.getDisplayedRowAtIndex(focused.rowIndex)
            if (!rowNode) return
            const colId = focused.column.getColId()
            let value = colId === 'shapefile_pcts'
                ? effectivePcts(rowNode.data).join('|')
                : api.getValue(focused.column, rowNode)
            e.preventDefault()
            e.clipboardData.setData('text/plain', String(value ?? ''))
        }
        document.addEventListener('copy', handleCopy)
        return () => document.removeEventListener('copy', handleCopy)
    }, [])

    // Paste handler
    useEffect(() => {
        function handlePaste(e) {
            const api = gridRef.current?.api
            if (!api) return
            const focused = api.getFocusedCell()
            if (!focused || focused.column.getColId() !== 'shapefile_pcts') return
            e.preventDefault()
            const text = (e.clipboardData || window.clipboardData).getData('text').trim()
            if (!text) return
            const lines = text.split(/\r?\n/).map(l => l.trim()).filter(Boolean)
            lines.forEach((line, i) => {
                const rowNode = api.getDisplayedRowAtIndex(focused.rowIndex + i)
                if (!rowNode || isExcluded(rowNode.data)) return
                rowNode.data.override = line
            })
            api.refreshCells({ force: true })
            setDirty(true)
            setSaveOk(false)
            const rows = []
            api.forEachNode(n => rows.push(n.data))
            setLiveRows(rows)
        }
        document.addEventListener('paste', handlePaste)
        return () => document.removeEventListener('paste', handlePaste)
    }, [])

    function handleBack() {
        if (dirty && !window.confirm('You have unsaved changes. Leave without saving?')) return
        onBack()
    }

    async function handleSave() {
        setSaving(true)
        setError(null)
        try {
            const rows = []
            gridRef.current.api.forEachNode(node => rows.push(node.data))
            await saveCounty(county, rows)
            setDirty(false)
            setSaveOk(true)
            setTimeout(() => setSaveOk(false), 2000)
        } catch (err) {
            setError(err.message)
        } finally {
            setSaving(false)
        }
    }

    async function handleFinalize() {
        try {
            await finalizeCounty(county)
            onBack()
        } catch (err) {
            setError(err.message)
        }
    }

    return (
        <div style={{ maxWidth: '100%', padding: '28px 32px', fontFamily: 'sans-serif' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 16, marginBottom: 8 }}>
                <button onClick={handleBack} style={{ background: 'none', border: 'none', cursor: 'pointer', color: '#555', fontSize: 13, padding: 0 }}>
                    &larr; Back to Summary
                </button>
                <h2 style={{ margin: 0 }}>{titleCase(county)} Editor</h2>
                <div style={{ marginLeft: 'auto', display: 'flex', gap: 10, alignItems: 'center' }}>
                    {dirty && <span style={{ fontSize: 12, color: '#e65100' }}>Unsaved changes</span>}
                    {saveOk && <span style={{ fontSize: 12, color: '#2e7d32' }}>Saved</span>}
                    {error && <span style={{ fontSize: 12, color: '#a00' }}>{error}</span>}
                    <button onClick={handleSave} disabled={!dirty || saving} style={{
                        padding: '8px 20px', fontSize: 13, borderRadius: 4,
                        border: '1px solid #888', cursor: !dirty || saving ? 'not-allowed' : 'pointer',
                        opacity: !dirty || saving ? 0.55 : 1,
                        background: dirty ? '#1a1a1a' : '#eee', color: dirty ? '#fff' : '#888',
                    }}>
                        {saving ? 'Saving...' : 'Save'}
                    </button>
                    <button onClick={handleFinalize} disabled={saving} style={{
                        padding: '8px 20px', fontSize: 13, borderRadius: 4,
                        border: '1px solid #2e7d32', cursor: saving ? 'not-allowed' : 'pointer',
                        background: '#2e7d32', color: '#fff', opacity: saving ? 0.55 : 1,
                    }}>
                        Mark Complete
                    </button>
                </div>
            </div>

            {!loading && (
                <div style={{ display: 'flex', gap: 8, fontSize: 13, color: '#555', marginBottom: 12, flexWrap: 'wrap' }}>
                    <span>{rowData.length} reported precincts</span>
                    <span style={{ color: '#ccc' }}>&middot;</span>
                    <span>{shapefilePcts.length} shapefile PCTs</span>
                    {orphanPcts.length > 0 && (
                        <>
                            <span style={{ color: '#ccc' }}>&middot;</span>
                            <span style={{ color: '#e65100' }}>{'⚠️'} {orphanPcts.length} orphan{orphanPcts.length !== 1 ? 's' : ''}</span>
                        </>
                    )}
                </div>
            )}

            {loading ? (
                <p style={{ color: '#888' }}>Loading...</p>
            ) : (
                <>
                    <div className="ag-theme-alpine" style={{ height: 'calc(100vh - 260px)', width: '100%', fontSize: 13 }}>
                        <AgGridReact
                            ref={gridRef}
                            rowData={rowData}
                            columnDefs={colDefs}
                            defaultColDef={defaultColDef}
                            context={context}
                            getRowStyle={getRowStyle}
                            onCellValueChanged={onCellValueChanged}
                            stopEditingWhenCellsLoseFocus
                            singleClickEdit
                            enableCellTextSelection
                            ensureDomOrder
                        />
                    </div>

                    {orphanPcts.length > 0 && (
                        <div style={{ marginTop: 16, border: '1px solid #ffe0b2', borderRadius: 4 }}>
                            <button onClick={() => setOrphanOpen(o => !o)} style={{
                                width: '100%', padding: '10px 14px', textAlign: 'left',
                                background: '#fff8f0', border: 'none', cursor: 'pointer',
                                fontSize: 13, fontWeight: 600, color: '#e65100',
                            }}>
                                {orphanOpen ? '\u{25BE}' : '\u{25B8}'} {orphanPcts.length} shapefile PCT{orphanPcts.length !== 1 ? 's' : ''} not matched
                            </button>
                            {orphanOpen && (
                                <div style={{ padding: '10px 14px', fontFamily: 'monospace', fontSize: 12, color: '#555', lineHeight: 1.8 }}>
                                    {orphanPcts.map(p => displayLabel(p)).join('  ·  ')}
                                </div>
                            )}
                        </div>
                    )}
                </>
            )}
        </div>
    )
}
