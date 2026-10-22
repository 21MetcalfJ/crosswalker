import { useCallback, useEffect, useMemo, useState } from 'react'
import { getAbsenteePreview, exportGpkg, exportXwalk } from '../api.js'

function titleCase(s) {
    if (!s) return ''
    return s.replace(/\w\S*/g, t => t.charAt(0).toUpperCase() + t.slice(1).toLowerCase())
}

export default function ExportPage({ onBack, onStartOver }) {
    const [preview, setPreview] = useState(null)
    const [loading, setLoading] = useState(true)
    const [exporting, setExporting] = useState(false)
    const [done, setDone] = useState(false)
    const [error, setError] = useState(null)

    // Per-county bucket overrides: county → Set of selected precincts
    // null means "all" (default)
    const [bucketOverrides, setBucketOverrides] = useState({})
    const [expandedCounty, setExpandedCounty] = useState(null)

    useEffect(() => {
        getAbsenteePreview()
            .then(data => setPreview(data))
            .catch(err => setError(err.message))
            .finally(() => setLoading(false))
    }, [])

    const absenteeCounties = useMemo(() => preview?.counties || [], [preview])
    const hasAbsentee = absenteeCounties.length > 0

    const getBucket = useCallback((county) => {
        if (bucketOverrides[county]) return bucketOverrides[county]
        const info = absenteeCounties.find(c => c.county === county)
        return info ? info.bucket_precincts : []
    }, [bucketOverrides, absenteeCounties])

    function togglePct(county, pct) {
        setBucketOverrides(prev => {
            const info = absenteeCounties.find(c => c.county === county)
            const allPcts = info?.bucket_precincts || []
            const current = prev[county] || allPcts
            const next = current.includes(pct)
                ? current.filter(p => p !== pct)
                : [...current, pct]
            return { ...prev, [county]: next }
        })
    }

    function selectAll(county) {
        setBucketOverrides(prev => {
            const next = { ...prev }
            delete next[county]
            return next
        })
    }

    async function handleExport() {
        setExporting(true)
        setError(null)
        try {
            // Build absentee bucket config
            const buckets = absenteeCounties.map(c => ({
                county: c.county,
                bucket_precincts: getBucket(c.county),
            }))
            const resp = await exportGpkg(hasAbsentee ? buckets : null)
            const blob = await resp.blob()
            const url = URL.createObjectURL(blob)
            const a = document.createElement('a')
            a.href = url
            a.download = 'crosswalked.gpkg'
            a.click()
            URL.revokeObjectURL(url)
            setDone(true)
        } catch (err) {
            setError(err.message)
        } finally {
            setExporting(false)
        }
    }

    async function handleXwalk() {
        setError(null)
        try {
            const resp = await exportXwalk()
            const name = (resp.headers.get('Content-Disposition') || '').match(/filename="([^"]+)"/)?.[1] || 'xwalk.csv'
            const url = URL.createObjectURL(await resp.blob())
            const a = document.createElement('a')
            a.href = url
            a.download = name
            a.click()
            URL.revokeObjectURL(url)
        } catch (err) {
            setError(err.message)
        }
    }

    if (done) {
        return (
            <div style={{ maxWidth: 600, margin: '80px auto', fontFamily: 'sans-serif', textAlign: 'center' }}>
                <h2>Export Complete</h2>
                <p style={{ color: '#555', marginBottom: 24 }}>GPKG file downloaded. You can close this tab or start over.</p>
                <div style={{ display: 'flex', gap: 10, justifyContent: 'center' }}>
                    <button onClick={onBack} style={btnStyle}>&larr; Back to Summary</button>
                    <button onClick={onStartOver} style={btnStyle}>Start Over</button>
                </div>
            </div>
        )
    }

    return (
        <div style={{ maxWidth: 700, margin: '40px auto', fontFamily: 'sans-serif', padding: '0 16px' }}>
            <button onClick={onBack} style={{ background: 'none', border: 'none', cursor: 'pointer', color: '#555', fontSize: 13, padding: 0, marginBottom: 8 }}>
                &larr; Back to Summary
            </button>
            <h2 style={{ margin: '4px 0 16px' }}>Export GeoPackage</h2>

            {loading && <p style={{ color: '#888' }}>Loading...</p>}
            {error && <p style={{ color: '#a00', background: '#fdd', padding: '9px 13px', borderRadius: 4, fontSize: 13, marginBottom: 16 }}>{error}</p>}

            {!loading && preview?.orphan_total > 0 && (
                <div style={{ background: '#fff8f0', border: '1px solid #ffe0b2', borderRadius: 4, padding: '12px 16px', marginBottom: 16 }}>
                    <p style={{ margin: 0, fontSize: 13, color: '#e65100', fontWeight: 600, marginBottom: 4 }}>
                        Unmatched Shapefile Precincts
                    </p>
                    <p style={{ margin: 0, fontSize: 13, color: '#333' }}>
                        {preview.orphan_total} shapefile precinct{preview.orphan_total !== 1 ? 's' : ''} across{' '}
                        {preview.orphan_counties} {preview.orphan_counties !== 1 ? 'counties' : 'county'}{' '}
                        have no matching reported precinct. These will be included in the export with zeroed results.
                    </p>
                </div>
            )}

            {!loading && !hasAbsentee && (
                <div style={{ marginBottom: 24 }}>
                    <p style={{ color: '#555', fontSize: 14 }}>
                        No absentee precincts to allocate. Ready to export.
                    </p>
                </div>
            )}

            {!loading && hasAbsentee && (
                <div style={{ marginBottom: 24 }}>
                    <div style={{ background: '#e3f2fd', border: '1px solid #90caf9', borderRadius: 4, padding: '12px 16px', marginBottom: 16 }}>
                        <p style={{ margin: 0, fontSize: 13, color: '#1565c0', fontWeight: 600, marginBottom: 4 }}>
                            Absentee Vote Allocation
                        </p>
                        <p style={{ margin: 0, fontSize: 13, color: '#333' }}>
                            Absentee precinct results will be proportionally distributed to the bucket precincts below,
                            based on each precinct's share of the election-day vote total.
                        </p>
                    </div>

                    {absenteeCounties.map(c => {
                        const bucket = getBucket(c.county)
                        const isExpanded = expandedCounty === c.county
                        const isCustom = !!bucketOverrides[c.county]
                        const allCount = c.bucket_precincts.length

                        return (
                            <div key={c.county} style={{ border: '1px solid #ddd', borderRadius: 4, marginBottom: 10, overflow: 'hidden' }}>
                                <div style={{ padding: '10px 14px', background: '#fafafa' }}>
                                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                                        <div>
                                            <span style={{ fontWeight: 600, fontSize: 14 }}>{titleCase(c.county)}</span>
                                            <span style={{ color: '#888', fontSize: 12, marginLeft: 10 }}>
                                                {c.absentee_precincts.length} absentee precinct{c.absentee_precincts.length !== 1 ? 's' : ''}
                                            </span>
                                        </div>
                                        <button
                                            onClick={() => setExpandedCounty(isExpanded ? null : c.county)}
                                            style={{ fontSize: 12, padding: '3px 10px', cursor: 'pointer', borderRadius: 3, border: '1px solid #aaa', background: '#fff' }}
                                        >
                                            {isExpanded ? 'Collapse' : 'Edit Bucket'}
                                        </button>
                                    </div>

                                    <div style={{ fontSize: 12, color: '#555', marginTop: 6 }}>
                                        <span style={{ color: '#1565c0' }}>Absentee: </span>
                                        {c.absentee_precincts.map(a => a.name).join(', ')}
                                    </div>
                                    <div style={{ fontSize: 12, color: '#555', marginTop: 2 }}>
                                        <span style={{ color: '#2e7d32' }}>Bucket: </span>
                                        {isCustom
                                            ? `${bucket.length} of ${allCount} precincts (custom)`
                                            : `All ${allCount} precincts in county`
                                        }
                                        {isCustom && (
                                            <button
                                                onClick={() => selectAll(c.county)}
                                                style={{ marginLeft: 8, fontSize: 11, padding: '1px 6px', cursor: 'pointer', border: '1px solid #aaa', borderRadius: 2, background: '#fff', color: '#555' }}
                                            >
                                                Reset to all
                                            </button>
                                        )}
                                    </div>
                                </div>

                                {isExpanded && (
                                    <div style={{ padding: '8px 14px', borderTop: '1px solid #eee', maxHeight: 250, overflowY: 'auto' }}>
                                        <div style={{ fontSize: 11, color: '#888', marginBottom: 6 }}>
                                            Uncheck precincts to exclude from absentee allocation:
                                        </div>
                                        {c.bucket_precincts.map(pct => (
                                            <label key={pct} style={{
                                                display: 'flex', alignItems: 'center', gap: 6,
                                                fontSize: 12, padding: '2px 0', cursor: 'pointer',
                                                color: bucket.includes(pct) ? '#333' : '#aaa',
                                            }}>
                                                <input
                                                    type="checkbox"
                                                    checked={bucket.includes(pct)}
                                                    onChange={() => togglePct(c.county, pct)}
                                                    style={{ cursor: 'pointer' }}
                                                />
                                                {pct}
                                            </label>
                                        ))}
                                    </div>
                                )}
                            </div>
                        )
                    })}
                </div>
            )}

            {!loading && (
                <div style={{ display: 'flex', gap: 10, justifyContent: 'center' }}>
                    <button onClick={onBack} style={btnStyle}>&larr; Back to Summary</button>
                    <button onClick={handleXwalk} style={btnStyle} title="Reported unit → Martin key, for precinct-merge">
                        Download crosswalk CSV
                    </button>
                    <button
                        onClick={handleExport}
                        disabled={exporting}
                        style={{
                            ...btnStyle, background: '#1a1a1a', color: '#fff', borderColor: '#1a1a1a',
                            opacity: exporting ? 0.5 : 1,
                        }}
                    >
                        {exporting ? 'Exporting...' : hasAbsentee ? 'Confirm & Export' : 'Download GPKG'}
                    </button>
                </div>
            )}
        </div>
    )
}

const btnStyle = { padding: '10px 22px', fontSize: 14, borderRadius: 4, border: '1px solid #aaa', cursor: 'pointer', background: '#fff' }
