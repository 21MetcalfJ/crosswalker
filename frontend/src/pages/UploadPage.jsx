import { useRef } from 'react'
import { uploadShapefile, uploadCsv } from '../api.js'

function UploadBox({ label, accept, onUpload, info }) {
    const inputRef = useRef()

    async function handleFile(file) {
        const fd = new FormData()
        fd.append('file', file)
        await onUpload(fd)
    }

    return (
        <div
            className={`upload-box${info ? ' uploaded' : ''}`}
            onClick={() => inputRef.current?.click()}
            onDragOver={(e) => { e.preventDefault(); e.currentTarget.classList.add('dragover') }}
            onDragLeave={(e) => e.currentTarget.classList.remove('dragover')}
            onDrop={(e) => {
                e.preventDefault()
                e.currentTarget.classList.remove('dragover')
                if (e.dataTransfer.files[0]) handleFile(e.dataTransfer.files[0])
            }}
        >
            <p style={{ fontWeight: 600, marginBottom: 12 }}>{label}</p>
            <input
                ref={inputRef}
                type="file"
                accept={accept}
                style={{ display: 'none' }}
                onChange={(e) => e.target.files[0] && handleFile(e.target.files[0])}
            />
            {info && (
                <p style={{ fontSize: 13, color: '#555', marginTop: 10 }}>
                    {info.filename} — {info.rows} rows, {info.columns.length} columns
                </p>
            )}
        </div>
    )
}

export default function UploadPage({ onShapefileUploaded, onCsvUploaded, shapefileInfo, csvInfo, onContinue }) {
    return (
        <div style={{ maxWidth: 800, margin: '60px auto', fontFamily: 'sans-serif', padding: '0 24px' }}>
            <div style={{ textAlign: 'center', marginBottom: 32 }}>
                <h1 style={{ fontSize: 28, fontWeight: 700 }}>Crosswalker</h1>
                <p style={{ color: '#666', fontSize: 14 }}>Crosswalk election results to precinct boundaries</p>
            </div>

            <div style={{ display: 'flex', gap: 20, marginBottom: 24, flexWrap: 'wrap' }}>
                <UploadBox
                    label="Geodata (.shp, .zip, .geojson, .gpkg)"
                    accept=".zip,.shp,.geojson,.json,.gpkg"
                    onUpload={async (fd) => {
                        const data = await uploadShapefile(fd)
                        onShapefileUploaded(data)
                    }}
                    info={shapefileInfo}
                />
                <UploadBox
                    label="CSV Results (.csv or .txt)"
                    accept=".csv,.txt"
                    onUpload={async (fd) => {
                        const data = await uploadCsv(fd)
                        onCsvUploaded(data)
                    }}
                    info={csvInfo}
                />
            </div>

            <button
                onClick={onContinue}
                disabled={!shapefileInfo || !csvInfo}
                style={{
                    padding: '10px 28px', fontSize: 14, borderRadius: 4,
                    border: '1px solid #1a1a1a', cursor: (!shapefileInfo || !csvInfo) ? 'not-allowed' : 'pointer',
                    background: (!shapefileInfo || !csvInfo) ? '#eee' : '#1a1a1a',
                    color: (!shapefileInfo || !csvInfo) ? '#888' : '#fff',
                    fontWeight: 600, opacity: (!shapefileInfo || !csvInfo) ? 0.5 : 1,
                }}
            >
                Continue to Configure
            </button>

            <style>{`
                .upload-box {
                    flex: 1; min-width: 260px; border: 2px dashed #ccc; border-radius: 8px;
                    padding: 32px 20px; text-align: center; cursor: pointer;
                    transition: border-color 0.2s, background 0.2s;
                    background: #fff;
                }
                .upload-box:hover, .upload-box.dragover { border-color: #666; background: #fafafa; }
                .upload-box.uploaded { border-color: #4caf50; background: #f1f8e9; }
            `}</style>
        </div>
    )
}
