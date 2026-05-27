import { useEffect, useState } from 'react'
import { autoDetect } from '../api.js'

export default function ConfigurePage({ shapefileColumns, csvColumns, onBack, onRun }) {
    const [shpPct, setShpPct] = useState('')
    const [shpCounty, setShpCounty] = useState('')
    const [shpFips, setShpFips] = useState('')
    const [csvPct, setCsvPct] = useState('')
    const [csvCounty, setCsvCounty] = useState('')
    const [resultsCols, setResultsCols] = useState([])

    useEffect(() => {
        autoDetect().then(data => {
            if (data.shapefile_pct_candidates?.length) setShpPct(data.shapefile_pct_candidates[0])
            if (data.csv_precinct_candidates?.length) setCsvPct(data.csv_precinct_candidates[0])
        }).catch(() => {})
    }, [])

    function toggleResult(col) {
        setResultsCols(prev =>
            prev.includes(col) ? prev.filter(c => c !== col) : [...prev, col]
        )
    }

    function handleRun() {
        onRun({
            shapefile_pct_col: shpPct,
            shapefile_county_col: shpCounty || null,
            shapefile_fips_col: shpFips || null,
            csv_precinct_col: csvPct,
            csv_county_col: csvCounty || null,
            results_cols: resultsCols,
        })
    }

    return (
        <div style={{ maxWidth: 800, margin: '48px auto', fontFamily: 'sans-serif', padding: '0 24px' }}>
            <button onClick={onBack} style={{ background: 'none', border: 'none', cursor: 'pointer', color: '#555', fontSize: 13, padding: 0, marginBottom: 16 }}>
                &larr; Back
            </button>
            <h2 style={{ marginBottom: 24 }}>Configure Columns</h2>
            <div style={{ display: 'flex', gap: 32, flexWrap: 'wrap', marginBottom: 24 }}>
                <div style={{ flex: 1, minWidth: 280 }}>
                    <h3 style={{ fontSize: 16, marginBottom: 12 }}>Shapefile</h3>
                    <label style={{ display: 'block', fontSize: 13, color: '#555', marginBottom: 10 }}>
                        Precinct column
                        <select value={shpPct} onChange={e => setShpPct(e.target.value)} style={selectStyle}>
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
                </div>
                <div style={{ flex: 1, minWidth: 280 }}>
                    <h3 style={{ fontSize: 16, marginBottom: 12 }}>CSV</h3>
                    <label style={{ display: 'block', fontSize: 13, color: '#555', marginBottom: 10 }}>
                        Precinct column
                        <select value={csvPct} onChange={e => setCsvPct(e.target.value)} style={selectStyle}>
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
