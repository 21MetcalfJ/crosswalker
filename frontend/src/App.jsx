import { useState } from 'react'
import UploadPage from './pages/UploadPage.jsx'
import ConfigurePage from './pages/ConfigurePage.jsx'
import CountySummaryPage from './pages/CountySummaryPage.jsx'
import CountyEditorPage from './pages/CountyEditorPage.jsx'
import ExportPage from './pages/ExportPage.jsx'
import { runCrosswalk } from './api.js'

export default function App() {
    const [step, setStep] = useState('upload')
    const [shapefileInfo, setShapefileInfo] = useState(null)
    const [csvInfo, setCsvInfo] = useState(null)
    const [selectedCounty, setSelectedCounty] = useState(null)
    const [useUidDisplay, setUseUidDisplay] = useState(false)

    if (step === 'upload') {
        return (
            <UploadPage
                onShapefileUploaded={setShapefileInfo}
                onCsvUploaded={setCsvInfo}
                shapefileInfo={shapefileInfo}
                csvInfo={csvInfo}
                onContinue={() => setStep('configure')}
            />
        )
    }

    if (step === 'configure') {
        return (
            <ConfigurePage
                shapefileColumns={shapefileInfo?.columns || []}
                csvColumns={csvInfo?.columns || []}
                onBack={() => setStep('upload')}
                onRun={async (config) => {
                    setUseUidDisplay(config.use_uid_display ?? false)
                    setStep('running')
                    try {
                        await runCrosswalk()
                        setStep('summary')
                    } catch (err) {
                        alert('Crosswalk failed: ' + err.message)
                        setStep('configure')
                    }
                }}
            />
        )
    }

    if (step === 'running') {
        return (
            <div style={{ maxWidth: 600, margin: '120px auto', textAlign: 'center', fontFamily: 'sans-serif' }}>
                <h2>Running Crosswalk...</h2>
                <p style={{ color: '#666' }}>Matching precincts. This may take a moment.</p>
                <div style={{
                    width: 40, height: 40, border: '4px solid #eee', borderTop: '4px solid #1a1a1a',
                    borderRadius: '50%', animation: 'spin 0.8s linear infinite', margin: '24px auto',
                }} />
                <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
            </div>
        )
    }

    if (step === 'summary') {
        return (
            <CountySummaryPage
                onEdit={(county) => { setSelectedCounty(county); setStep('editor') }}
                onExport={() => setStep('export')}
                onBack={() => setStep('upload')}
            />
        )
    }

    if (step === 'editor') {
        return (
            <CountyEditorPage
                county={selectedCounty}
                useUidDisplay={useUidDisplay}
                onBack={() => setStep('summary')}
            />
        )
    }

    if (step === 'export') {
        return (
            <ExportPage
                onBack={() => setStep('summary')}
                onStartOver={() => window.location.reload()}
            />
        )
    }

    return null
}
