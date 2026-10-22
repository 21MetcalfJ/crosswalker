const BASE = '/api'

async function _json(r) {
    if (!r.ok) {
        let detail = r.statusText
        try { detail = (await r.json()).detail ?? r.statusText } catch {}
        throw new Error(detail)
    }
    return r.json()
}

export async function uploadShapefile(formData) {
    return _json(await fetch(`${BASE}/upload/shapefile`, { method: 'POST', body: formData }))
}

export async function uploadCsv(formData) {
    return _json(await fetch(`${BASE}/upload/csv`, { method: 'POST', body: formData }))
}

export async function autoDetect() {
    return _json(await fetch(`${BASE}/configure/auto-detect`))
}

export async function configure(config) {
    return _json(await fetch(`${BASE}/configure`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(config),
    }))
}

export async function runCrosswalk() {
    return _json(await fetch(`${BASE}/crosswalk/run`, { method: 'POST' }))
}

export async function getCounties() {
    return _json(await fetch(`${BASE}/counties`))
}

export async function getCounty(name) {
    return _json(await fetch(`${BASE}/county/${encodeURIComponent(name)}`))
}

export async function saveCounty(name, rows) {
    return _json(await fetch(`${BASE}/county/${encodeURIComponent(name)}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ rows }),
    }))
}

export async function finalizeCounty(name) {
    return _json(await fetch(`${BASE}/county/${encodeURIComponent(name)}/finalize`, {
        method: 'POST',
    }))
}

export async function getAbsenteePreview() {
    return _json(await fetch(`${BASE}/export/absentee-preview`))
}

export async function exportGpkg(absenteeBuckets = null) {
    const body = {}
    if (absenteeBuckets) {
        body.absentee_buckets = absenteeBuckets
    }
    const resp = await fetch(`${BASE}/export`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
    })
    if (!resp.ok) {
        let detail = resp.statusText
        try { detail = (await resp.json()).detail ?? resp.statusText } catch {}
        throw new Error(detail)
    }
    return resp
}

// CSV crosswalk for Martin (26_vh_mvt/precinct-merge): reported unit -> UNIQUE_ID key / consolidation
export async function exportXwalk() {
    const resp = await fetch(`${BASE}/export/xwalk`)
    if (!resp.ok) {
        let detail = resp.statusText
        try { detail = (await resp.json()).detail ?? resp.statusText } catch {}
        throw new Error(detail)
    }
    return resp
}
