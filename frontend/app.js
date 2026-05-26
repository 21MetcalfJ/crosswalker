/* Crosswalker — frontend app.js */
/* global fetch */

// ── State ─────────────────────────────────────────────────────────────────
const state = {
    shapefileUploaded: false,
    csvUploaded: false,
    shapefileColumns: [],
    csvColumns: [],
    crosswalkRows: [],
    shapefilePcts: [],
}

// ── Step Navigation ───────────────────────────────────────────────────────
const panels = {
    upload: document.getElementById('step-upload'),
    configure: document.getElementById('step-configure'),
    running: document.getElementById('step-running'),
    review: document.getElementById('step-review'),
    export: document.getElementById('step-export'),
}
const stepIndicators = document.querySelectorAll('#steps .step')

function showStep(name) {
    Object.values(panels).forEach(p => p.classList.remove('active'))
    panels[name].classList.add('active')

    const stepMap = { upload: 1, configure: 2, running: 3, review: 4, export: 5 }
    const current = stepMap[name] || 1
    stepIndicators.forEach(el => {
        const n = parseInt(el.dataset.step)
        el.classList.toggle('active', n === current)
        el.classList.toggle('done', n < current)
    })
}

// ── API helpers ───────────────────────────────────────────────────────────
async function api(method, path, body, isFile = false) {
    const opts = { method, credentials: 'same-origin' }
    if (isFile) {
        opts.body = body  // FormData
    } else if (body) {
        opts.headers = { 'Content-Type': 'application/json' }
        opts.body = JSON.stringify(body)
    }
    const resp = await fetch('/api' + path, opts)
    if (!resp.ok) {
        const err = await resp.json().catch(() => ({ detail: resp.statusText }))
        throw new Error(err.detail || resp.statusText)
    }
    return resp
}

async function apiJson(method, path, body) {
    const resp = await api(method, path, body)
    return resp.json()
}

// ── Upload ────────────────────────────────────────────────────────────────
function setupUpload(inputId, dropId, statusId, endpoint, onSuccess) {
    const input = document.getElementById(inputId)
    const dropZone = document.getElementById(dropId)
    const statusEl = document.getElementById(statusId)

    async function handleFile(file) {
        statusEl.textContent = `Uploading ${file.name}...`
        const fd = new FormData()
        fd.append('file', file)
        try {
            const resp = await api('POST', endpoint, fd, true)
            const data = await resp.json()
            statusEl.textContent = `${data.filename} — ${data.rows} rows, ${data.columns.length} columns`
            dropZone.classList.add('uploaded')
            onSuccess(data)
        } catch (err) {
            statusEl.textContent = `Error: ${err.message}`
        }
    }

    input.addEventListener('change', () => { if (input.files[0]) handleFile(input.files[0]) })
    dropZone.addEventListener('click', (e) => { if (e.target !== input) input.click() })
    dropZone.addEventListener('dragover', (e) => { e.preventDefault(); dropZone.classList.add('dragover') })
    dropZone.addEventListener('dragleave', () => dropZone.classList.remove('dragover'))
    dropZone.addEventListener('drop', (e) => {
        e.preventDefault()
        dropZone.classList.remove('dragover')
        if (e.dataTransfer.files[0]) handleFile(e.dataTransfer.files[0])
    })
}

function checkUploadReady() {
    document.getElementById('btn-to-configure').disabled =
        !(state.shapefileUploaded && state.csvUploaded)
}

setupUpload('input-shapefile', 'drop-shapefile', 'status-shapefile', '/upload/shapefile', (data) => {
    state.shapefileUploaded = true
    state.shapefileColumns = data.columns
    checkUploadReady()
})
setupUpload('input-csv', 'drop-csv', 'status-csv', '/upload/csv', (data) => {
    state.csvUploaded = true
    state.csvColumns = data.columns
    checkUploadReady()
})

document.getElementById('btn-to-configure').addEventListener('click', () => {
    populateConfigSelects()
    showStep('configure')
})

// ── Configure ─────────────────────────────────────────────────────────────
function populateConfigSelects() {
    const shpCols = state.shapefileColumns
    const csvCols = state.csvColumns

    fillSelect('sel-shp-pct', shpCols)
    fillSelect('sel-shp-county', shpCols, true)
    fillSelect('sel-shp-fips', shpCols, true)
    fillSelect('sel-csv-pct', csvCols)
    fillSelect('sel-csv-county', csvCols, true)

    // Auto-detect precinct columns
    apiJson('GET', '/configure/auto-detect').then(data => {
        autoSelect('sel-shp-pct', data.shapefile_pct_candidates)
        autoSelect('sel-csv-pct', data.csv_precinct_candidates)
    }).catch(() => {})

    // Results checkboxes
    const container = document.getElementById('results-checkboxes')
    container.innerHTML = ''
    csvCols.forEach(col => {
        const label = document.createElement('label')
        const cb = document.createElement('input')
        cb.type = 'checkbox'
        cb.value = col
        cb.name = 'results_col'
        label.appendChild(cb)
        label.appendChild(document.createTextNode(' ' + col))
        container.appendChild(label)
    })
}

function fillSelect(id, cols, optional = false) {
    const sel = document.getElementById(id)
    const current = sel.value
    sel.innerHTML = ''
    if (optional) {
        const opt = document.createElement('option')
        opt.value = ''
        opt.textContent = '— none —'
        sel.appendChild(opt)
    }
    cols.forEach(c => {
        const opt = document.createElement('option')
        opt.value = c
        opt.textContent = c
        sel.appendChild(opt)
    })
    if (current && cols.includes(current)) sel.value = current
}

function autoSelect(id, candidates) {
    if (candidates.length > 0) {
        document.getElementById(id).value = candidates[0]
    }
}

document.getElementById('btn-back-upload').addEventListener('click', () => showStep('upload'))

document.getElementById('btn-run-crosswalk').addEventListener('click', async () => {
    const resultsCols = Array.from(
        document.querySelectorAll('input[name="results_col"]:checked')
    ).map(cb => cb.value)

    const config = {
        shapefile_pct_col: document.getElementById('sel-shp-pct').value,
        shapefile_county_col: document.getElementById('sel-shp-county').value || null,
        shapefile_fips_col: document.getElementById('sel-shp-fips').value || null,
        csv_precinct_col: document.getElementById('sel-csv-pct').value,
        csv_county_col: document.getElementById('sel-csv-county').value || null,
        results_cols: resultsCols,
    }

    showStep('running')

    try {
        await apiJson('POST', '/configure', config)
        const summary = await apiJson('POST', '/crosswalk/run')
        const results = await apiJson('GET', '/crosswalk/results')
        state.crosswalkRows = results.rows
        state.shapefilePcts = results.shapefile_pcts
        renderReviewTable()
        showStep('review')
    } catch (err) {
        alert('Crosswalk failed: ' + err.message)
        showStep('configure')
    }
})

// ── Review Table ──────────────────────────────────────────────────────────
function renderReviewTable() {
    const tbody = document.getElementById('review-body')
    tbody.innerHTML = ''

    const rows = state.crosswalkRows
    const matched = rows.filter(r => r.pct_matched).length
    const unmatched = rows.filter(r => !r.pct_matched && r.match_method !== 'admin_bucket').length
    const admin = rows.filter(r => r.match_method === 'admin_bucket').length

    document.getElementById('review-summary').innerHTML =
        `<span><strong>${rows.length}</strong> precincts</span>` +
        `<span style="background:#e8f5e9"><strong>${matched}</strong> matched</span>` +
        `<span style="background:#ffebee"><strong>${unmatched}</strong> unmatched</span>` +
        (admin ? `<span style="background:#e3f2fd"><strong>${admin}</strong> admin</span>` : '')

    rows.forEach((row, idx) => {
        const tr = document.createElement('tr')
        tr.className = getRowClass(row)
        tr.dataset.idx = idx

        tr.innerHTML = `
            <td>${esc(row.precinct_report)}</td>
            <td>${esc(row.pct_matched)}</td>
            <td>${esc(row.match_method)}</td>
            <td>${row.confidence ?? ''}</td>
            <td class="alt-cell" title="${esc(row.fuzzy_candidate_2)}">${esc(row.fuzzy_candidate_2)}</td>
            <td class="alt-cell" title="${esc(row.fuzzy_candidate_3)}">${esc(row.fuzzy_candidate_3)}</td>
            <td><input type="text" value="${esc(row.manual_match || '')}" data-field="manual_match" data-idx="${idx}" list="pct-datalist"></td>
            <td><input type="text" value="${esc(row.notes || '')}" data-field="notes" data-idx="${idx}" style="width:120px"></td>
        `
        tbody.appendChild(tr)
    })

    // Build datalist for PCT autocomplete
    let datalist = document.getElementById('pct-datalist')
    if (!datalist) {
        datalist = document.createElement('datalist')
        datalist.id = 'pct-datalist'
        document.body.appendChild(datalist)
    }
    datalist.innerHTML = state.shapefilePcts.map(p => `<option value="${esc(p)}">`).join('')

    // Handle input changes
    tbody.addEventListener('change', (e) => {
        if (e.target.matches('input[data-field]')) {
            const idx = parseInt(e.target.dataset.idx)
            const field = e.target.dataset.field
            state.crosswalkRows[idx][field] = e.target.value
        }
    })

    // Orphan panel
    renderOrphans()

    // Filters
    setupFilters()
}

function getRowClass(row) {
    const m = row.match_method
    if (m === 'admin_bucket') return 'admin'
    if (m === 'none') return 'none'
    if (m.startsWith('fuzzy')) return 'fuzzy'
    if (m.startsWith('normalized') || m === 'numeric_id') return 'normalized'
    if (m.startsWith('exact')) return 'exact'
    return ''
}

function renderOrphans() {
    const claimed = new Set()
    state.crosswalkRows.forEach(r => {
        const eff = r.manual_match || r.pct_matched
        if (eff) eff.split('|').forEach(p => claimed.add(p.trim()))
    })
    const orphans = state.shapefilePcts.filter(p => !claimed.has(p))

    const panel = document.getElementById('orphan-panel')
    const toggle = document.getElementById('orphan-toggle')
    const list = document.getElementById('orphan-list')

    if (orphans.length === 0) {
        panel.style.display = 'none'
        return
    }
    panel.style.display = 'block'
    toggle.textContent = `${orphans.length} shapefile PCT${orphans.length !== 1 ? 's' : ''} not matched to any reported precinct`
    list.textContent = orphans.join('  ·  ')

    toggle.onclick = () => {
        list.style.display = list.style.display === 'none' ? 'block' : 'none'
    }
}

function setupFilters() {
    const filterInput = document.getElementById('filter-input')
    const filterMethod = document.getElementById('filter-method')

    function applyFilters() {
        const text = filterInput.value.toLowerCase()
        const method = filterMethod.value
        const rows = document.querySelectorAll('#review-body tr')
        rows.forEach(tr => {
            const idx = parseInt(tr.dataset.idx)
            const row = state.crosswalkRows[idx]
            const textMatch = !text || row.precinct_report.toLowerCase().includes(text)
            const methodMatch = !method || row.match_method === method ||
                (method === 'fuzzy_pct' && row.match_method.startsWith('fuzzy')) ||
                (method === 'exact_pct' && row.match_method.startsWith('exact')) ||
                (method === 'normalized_pct' && (row.match_method.startsWith('normalized') || row.match_method === 'numeric_id'))
            tr.style.display = (textMatch && methodMatch) ? '' : 'none'
        })
    }

    filterInput.addEventListener('input', applyFilters)
    filterMethod.addEventListener('change', applyFilters)
}

function esc(s) {
    if (s == null) return ''
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')
}

// ── Save / Export ─────────────────────────────────────────────────────────
document.getElementById('btn-save-review').addEventListener('click', async () => {
    const btn = document.getElementById('btn-save-review')
    btn.disabled = true
    btn.textContent = 'Saving...'
    try {
        await apiJson('POST', '/crosswalk/update', { rows: state.crosswalkRows })
        btn.textContent = 'Saved!'
        setTimeout(() => { btn.textContent = 'Save Changes'; btn.disabled = false }, 1500)
    } catch (err) {
        alert('Save failed: ' + err.message)
        btn.textContent = 'Save Changes'
        btn.disabled = false
    }
})

document.getElementById('btn-export').addEventListener('click', async () => {
    const btn = document.getElementById('btn-export')
    btn.disabled = true
    btn.textContent = 'Exporting...'
    try {
        // Save first
        await apiJson('POST', '/crosswalk/update', { rows: state.crosswalkRows })
        // Then export
        const resp = await api('POST', '/export')
        const blob = await resp.blob()
        const url = URL.createObjectURL(blob)
        const a = document.createElement('a')
        a.href = url
        a.download = 'crosswalked.gpkg'
        a.click()
        URL.revokeObjectURL(url)

        document.getElementById('export-status').textContent =
            'GPKG file downloaded. You can close this tab or start over.'
        showStep('export')
    } catch (err) {
        alert('Export failed: ' + err.message)
    } finally {
        btn.textContent = 'Export GPKG →'
        btn.disabled = false
    }
})

document.getElementById('btn-back-configure').addEventListener('click', () => showStep('configure'))
document.getElementById('btn-start-over').addEventListener('click', () => location.reload())
