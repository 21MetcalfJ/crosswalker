import { useState } from 'react'
import { exportGpkg } from '../api.js'

export default function ExportPage({ onBack, onStartOver }) {
    const [exporting, setExporting] = useState(false)
    const [done, setDone] = useState(false)
    const [error, setError] = useState(null)

    async function handleExport() {
        setExporting(true)
        setError(null)
        try {
            const resp = await exportGpkg()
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

    return (
        <div style={{ maxWidth: 600, margin: '80px auto', fontFamily: 'sans-serif', textAlign: 'center' }}>
            {!done ? (
                <>
                    <h2>Export GeoPackage</h2>
                    <p style={{ color: '#666', marginBottom: 24 }}>
                        Generate a GPKG file with matched geometry and results attributes.
                    </p>
                    {error && <p style={{ color: '#a00', marginBottom: 16 }}>{error}</p>}
                    <div style={{ display: 'flex', gap: 10, justifyContent: 'center' }}>
                        <button onClick={onBack} style={btnStyle}>&larr; Back to Summary</button>
                        <button onClick={handleExport} disabled={exporting} style={{
                            ...btnStyle, background: '#1a1a1a', color: '#fff', borderColor: '#1a1a1a',
                            opacity: exporting ? 0.5 : 1,
                        }}>
                            {exporting ? 'Exporting...' : 'Download GPKG'}
                        </button>
                    </div>
                </>
            ) : (
                <>
                    <h2>Export Complete</h2>
                    <p style={{ color: '#555', marginBottom: 24 }}>GPKG file downloaded. You can close this tab or start over.</p>
                    <div style={{ display: 'flex', gap: 10, justifyContent: 'center' }}>
                        <button onClick={onBack} style={btnStyle}>&larr; Back to Summary</button>
                        <button onClick={onStartOver} style={btnStyle}>Start Over</button>
                    </div>
                </>
            )}
        </div>
    )
}

const btnStyle = { padding: '10px 22px', fontSize: 14, borderRadius: 4, border: '1px solid #aaa', cursor: 'pointer', background: '#fff' }
