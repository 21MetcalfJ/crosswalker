import { useEffect, useState } from 'react'
import { autoDetect, configure as apiConfigure } from '../api.js'

export default function ConfigurePage({ shapefileColumns, csvColumns, onBack, onRun }) {
    const [shpPct, setShpPct] = useState('')
    const [shpCounty, setShpCounty] = useState('')
    const [shpFips, setShpFips] = useState('')
    const [csvPct, setCsvPct] = useState('')
    const [csvCounty, setCsvCounty] = useState('')
    const [resultsCols, setResultsCols] = useState([])
    const [hasUniqueId, setHasUniqueId] = useState(false)
    const [useUidDisplay, setUseUidDisplay] = useState(false)
    const [warnings, setWarnings] = useState([])
    const [error, setError] = useState(null)

    useEffect(() => {
        autoDetect().then(data => {
            if (data.shapefile_pct_candidates?.length) setShpPct(data.shapefile_pct_candidates[0])
            if (data.shapefile_county_candidates?.length) setShpCounty(data.shapefile_county_candidates[0])
            if (data.shapefile_fips_candidates?.length) setShpFips(data.shapefile_fips_candidates[0])
            if (data.csv_precinct_candidates?.length) setCsvPct(data.csv_precinct_candidates[0])
            if (data.csv_county_candidates?.length) setCsvCounty(data.csv_county_candidates[0])
            if (data.csv_results_candidates?.length) setResultsCols(data.csv_results_candidates)
            if (data.has_unique_id) { setHasUniqueId(true); setUseUidDisplay(true) }
        }).catch(() => {})
    }, [])

    function toggleResult(col) {
        setResultsCols(prev =>
            prev.includes(col) ? prev.filter(c => c !== col) : [...prev, col]
        )
    }

    async function handleRun() {
        setError(null)
        setWarnings([])
        const config = {
            shapefile_pct_col: shpPct,
            shapefile_county_col: shpCounty || null,
            shapefile_fips_col: shpFips || null,
            csv_precinct_col: csvPct,
            csv_county_col: csvCounty || null,
            results_cols: resultsCols,
            use_uid_display: useUidDisplay,
        }
        try {
            const result = await apiConfigure(config)
            if (result.warnings?.length) {
                setWarnings(result.warnings)
            }
            onRun(config)
        } catch (err) {
            setError(err.message)
        }
    }

    return (
        <div style={{ maxWidth: 800, margin: '48px auto', fontFamily: 'sans-serif', padding: '0 24px' }}>
            <button onClick={onBack} style={{ background: 'none', border: 'none', cursor: 'pointer', color: '#555', fontSize: 13, padding: 0, marginBottom: 16 }}>
                &larr; Back
            </button>
            <h2 style={{ marginBottom: 24 }}>Configure Columns</h2>

            {warnings.map((w, i) => (
                <div key={i} style={{ background: '#fff8f0', border: '1px solid #ffe0b2', borderRadius: 4, padding: '10px 14px', marginBottom: 12, fontSize: 13, color: '#e65100' }}>
                    {'⚠️'} {w}
                </div>
            ))}
            {error && (
                <div style={{ background: '#fdd', border: '1px solid #e88', borderRadius: 4, padding: '10px 14px', marginBottom: 12, fontSize: 13, color: '#a00' }}>
                    {error}
                </div>
            )}

            <div style={{ display: 'flex', gap: 32, flexWrap: 'wrap', marginBottom: 24 }}>
                <div style={{ flex: 1, minWidth: 280 }}>
                    <h3 style={{ fontSize: 16, marginBottom: 12 }}>Shapefile</h3>
                    <label style={{ display: 'block', fontSize: 13, color: '#555', marginBottom: 10 }}>
                        Precinct column *
                        <select value={shpPct} onChange={e => setShpPct(e.target.value)} style={selectStyle}>
                            <option value="">— select —</option>
                            {shapefileColumns.map(c => <option key={c} value={c}>{c}</option>)}
                        </select>
                    </label>
                    <label style={{ display: 'block', fontSize: 13, color: '#555', marginBottom: 10 }}>
                        County column (optional)
                        <select value={shpCounty} onChange={e => setShpCounty(e.target.value)} style={selectStyle}>
                            <option value="">— none —</option>
                            {shapefileColumns.map(c => <option key={c} value={c}>{c}</option>)}
                        </select>
                    </label>
                    <label style={{ display: 'block', fontSize: 13, color: '#555', marginBottom: 10 }}>
                        FIPS column (optional)
                        <select value={shpFips} onChange={e => setShpFips(e.target.value)} style={selectStyle}>
                            <option value="">— none —</option>
                            {shapefileColumns.map(c => <option key={c} value={c}>{c}</option>)}
                        </select>
                    </label>
                    {hasUniqueId && (
                        <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, color: '#555', marginTop: 6, cursor: 'pointer' }}>
                            <input type="checkbox" checked={useUidDisplay} onChange={e => setUseUidDisplay(e.target.checked)} />
                            Show UNIQUE_ID codes in editor
                            <span style={{ fontSize: 11, color: '#999' }}>(easier QC when codes differ from precinct names)</span>
                        </label>
                    )}
                </div>
                <div style={{ flex: 1, minWidth: 280 }}>
                    <h3 style={{ fontSize: 16, marginBottom: 12 }}>CSV</h3>
                    <label style={{ display: 'block', fontSize: 13, color: '#555', marginBottom: 10 }}>
                        Precinct column *
                        <select value={csvPct} onChange={e => setCsvPct(e.target.value)} style={selectStyle}>
                            <option value="">— select —</option>
                            {csvColumns.map(c => <option key={c} value={c}>{c}</option>)}
                        </select>
                    </label>
                    <label style={{ display: 'block', fontSize: 13, color: '#555', marginBottom: 10 }}>
                        County column (optional)
                        <select value={csvCounty} onChange={e => setCsvCounty(e.target.value)} style={selectStyle}>
                            <option value="">— none —</option>
                            {csvColumns.map(c => <option key={c} value={c}>{c}</option>)}
                        </select>
                    </label>
                    <h4 style={{ fontSize: 14, marginTop: 12, marginBottom: 8 }}>Results columns</h4>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px 16px', maxHeight: 200, overflowY: 'auto' }}>
                        {csvColumns.map(col => (
                            <label key={col} style={{ fontSize: 13, cursor: 'pointer' }}>
                                <input
                                    type="checkbox"
                                    checked={resultsCols.includes(col)}
                                    onChange={() => toggleResult(col)}
                                />
                                {' '}{col}
                            </label>
                        ))}
                    </div>
                </div>
            </div>
            <div style={{ display: 'flex', gap: 10, marginTop: 20 }}>
                <button onClick={onBack} style={btnStyle}>Back</button>
                <button onClick={handleRun} style={{ ...btnStyle, background: '#1a1a1a', color: '#fff', borderColor: '#1a1a1a' }}>
                    Run Crosswalk
                </button>
            </div>
        </div>
    )
}

const selectStyle = { display: 'block', width: '100%', padding: '6px 10px', border: '1px solid #ccc', borderRadius: 4, fontSize: 14, marginTop: 4 }
const btnStyle = { padding: '10px 22px', fontSize: 14, borderRadius: 4, border: '1px solid #aaa', cursor: 'pointer', background: '#fff' }
