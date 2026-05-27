import { useEffect, useState } from 'react'
import { getCounties, finalizeCounty } from '../api.js'

const STATUS_ICON = { green: '\u{1F7E2}', yellow: '\u{1F7E1}', red: '\u{1F534}' }

function titleCase(s) {
    if (!s) return ''
    return s.replace(/\w\S*/g, t => t.charAt(0).toUpperCase() + t.slice(1).toLowerCase())
}

const th = { padding: '8px 12px', textAlign: 'left', fontSize: 13, fontWeight: 600,
             borderBottom: '2px solid #ddd', whiteSpace: 'nowrap' }
const td = { padding: '7px 12px', fontSize: 13, borderBottom: '1px solid #eee' }

export default function CountySummaryPage({ onEdit, onExport, onBack }) {
    const [counties, setCounties] = useState([])
    const [loading, setLoading] = useState(true)
    const [error, setError] = useState(null)
    const [sortKey, setSortKey] = useState('county')
    const [sortDir, setSortDir] = useState('asc')

    async function refresh() {
        setLoading(true)
        try {
            const data = await getCounties()
            setCounties(data.counties)
        } catch (err) {
            setError(err.message)
        } finally {
            setLoading(false)
        }
    }

    useEffect(() => { refresh() }, [])

    async function handleFinalize(county) {
        try {
            const result = await finalizeCounty(county)
            setCounties(prev => prev.map(c =>
                c.county === county ? { ...c, finalized: result.finalized } : c
            ))
        } catch (err) {
            setError(err.message)
        }
    }

    const anyRed = counties.some(c => c.status === 'red')
    const totalPcts = counties.reduce((s, c) => s + c.precincts, 0)
    const anyOrphans = counties.some(c => (c.orphan_count ?? 0) > 0)
    const orphanCountyCount = counties.filter(c => (c.orphan_count ?? 0) > 0).length

    const STATUS_ORDER = { red: 0, yellow: 1, green: 2 }
    const sortedCounties = [...counties].sort((a, b) => {
        let cmp = 0
        if (sortKey === 'county') {
            cmp = a.county.localeCompare(b.county)
        } else {
            cmp = (STATUS_ORDER[a.status] ?? 9) - (STATUS_ORDER[b.status] ?? 9)
            if (cmp === 0) cmp = a.county.localeCompare(b.county)
        }
        return sortDir === 'asc' ? cmp : -cmp
    })

    function handleSort(key) {
        if (sortKey === key) setSortDir(d => d === 'asc' ? 'desc' : 'asc')
        else { setSortKey(key); setSortDir('asc') }
    }

    function sortIndicator(key) {
        if (sortKey !== key) return <span style={{ color: '#bbb', marginLeft: 4 }}>{'↕'}</span>
        return <span style={{ marginLeft: 4 }}>{sortDir === 'asc' ? '↑' : '↓'}</span>
    }

    return (
        <div style={{ maxWidth: 960, margin: '40px auto', fontFamily: 'sans-serif', padding: '0 16px' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 24 }}>
                <div>
                    <button onClick={onBack} style={{ background: 'none', border: 'none', cursor: 'pointer', color: '#555', fontSize: 13, padding: 0 }}>
                        &larr; Back
                    </button>
                    <h2 style={{ margin: '4px 0 0' }}>County Summary</h2>
                    <p style={{ color: '#888', fontSize: 13, margin: 0 }}>
                        {counties.length} {counties.length === 1 ? 'group' : 'counties'} &middot; {totalPcts.toLocaleString()} precincts
                    </p>
                </div>
                <button
                    onClick={onExport}
                    disabled={loading}
                    style={{
                        padding: '10px 24px', fontSize: 14, borderRadius: 4,
                        border: '1px solid #888', cursor: loading ? 'not-allowed' : 'pointer',
                        background: loading ? '#eee' : '#1a1a1a', color: loading ? '#888' : '#fff',
                        opacity: loading ? 0.5 : 1,
                    }}
                >
                    Export GPKG
                </button>
            </div>

            {anyRed && (
                <p style={{ background: '#fff3cd', border: '1px solid #f9a825', borderRadius: 4, padding: '9px 13px', fontSize: 13, marginBottom: 16 }}>
                    {'\u{1F534}'} {counties.filter(c => c.status === 'red').length} group(s) have unmatched precincts. Open the editor to resolve.
                </p>
            )}

            {anyOrphans && (
                <p style={{ background: '#fff8f0', border: '1px solid #ffe0b2', borderRadius: 4, padding: '9px 13px', fontSize: 13, marginBottom: 16 }}>
                    {'⚠️'} {orphanCountyCount} group(s) have shapefile precincts not matched to any reported precinct.
                </p>
            )}

            {error && <p style={{ color: '#a00', background: '#fdd', padding: '9px 13px', borderRadius: 4, fontSize: 13, marginBottom: 16 }}>{error}</p>}

            {loading ? (
                <p style={{ color: '#888' }}>Loading...</p>
            ) : (
                <table style={{ width: '100%', borderCollapse: 'collapse' }}>
                    <thead>
                        <tr style={{ background: '#f9f9f9' }}>
                            <th style={{ ...th, cursor: 'pointer', userSelect: 'none' }} onClick={() => handleSort('county')}>
                                County{sortIndicator('county')}
                            </th>
                            <th style={{ ...th, textAlign: 'right' }}>Precincts</th>
                            <th style={{ ...th, textAlign: 'right' }}>Shp PCTs</th>
                            <th style={{ ...th, textAlign: 'right' }}>Exact</th>
                            <th style={{ ...th, textAlign: 'right' }}>Fuzzy</th>
                            <th style={{ ...th, textAlign: 'right' }}>Unmatched</th>
                            <th style={{ ...th, textAlign: 'right' }}>Skipped</th>
                            <th style={{ ...th, textAlign: 'right' }}>Abs.</th>
                            <th style={{ ...th, textAlign: 'right' }}>Orphans</th>
                            <th style={{ ...th, cursor: 'pointer', userSelect: 'none' }} onClick={() => handleSort('status')}>
                                Status{sortIndicator('status')}
                            </th>
                            <th style={{ ...th, textAlign: 'center' }}>Done</th>
                            <th style={th}></th>
                        </tr>
                    </thead>
                    <tbody>
                        {sortedCounties.map(c => (
                            <tr key={c.county} style={{ background: (c.finalized || c.status === 'green') ? '#d4edda' : undefined }}>
                                <td style={td}>{titleCase(c.county)}</td>
                                <td style={{ ...td, textAlign: 'right' }}>{c.precincts}</td>
                                <td style={{ ...td, textAlign: 'right', color: '#555' }}>{c.shapefile_pcts ?? '—'}</td>
                                <td style={{ ...td, textAlign: 'right', color: '#2e7d32' }}>{c.exact}</td>
                                <td style={{ ...td, textAlign: 'right', color: '#e65100' }}>{c.fuzzy}</td>
                                <td style={{ ...td, textAlign: 'right', color: c.unmatched > 0 ? '#c00' : undefined, fontWeight: c.unmatched > 0 ? 700 : undefined }}>{c.unmatched}</td>
                                <td style={{ ...td, textAlign: 'right', color: '#888' }}>{c.skipped}</td>
                                <td style={{ ...td, textAlign: 'right', color: (c.absentee ?? 0) > 0 ? '#1565c0' : '#aaa' }}>{(c.absentee ?? 0) || '—'}</td>
                                <td style={{ ...td, textAlign: 'right', color: (c.orphan_count ?? 0) > 0 ? '#e65100' : '#aaa' }}>
                                    {(c.orphan_count ?? 0) > 0 ? `⚠️ ${c.orphan_count}` : '—'}
                                </td>
                                <td style={td}>{STATUS_ICON[c.status] ?? c.status}</td>
                                <td style={{ ...td, textAlign: 'center' }}>
                                    <input
                                        type="checkbox"
                                        checked={!!c.finalized || c.status === 'green'}
                                        onChange={() => handleFinalize(c.county)}
                                        style={{ cursor: 'pointer', width: 16, height: 16 }}
                                    />
                                </td>
                                <td style={td}>
                                    <button
                                        onClick={() => onEdit(c.county)}
                                        style={{ fontSize: 12, padding: '4px 12px', cursor: 'pointer', borderRadius: 3, border: '1px solid #aaa', background: '#fff' }}
                                    >
                                        Edit
                                    </button>
                                </td>
                            </tr>
                        ))}
                    </tbody>
                </table>
            )}
        </div>
    )
}
