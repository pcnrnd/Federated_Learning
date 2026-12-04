import { useState } from 'react'
import {
  MAPPING_COLUMN_TYPES,
  MAPPING_SOURCE_FORMATS,
  mappingRows,
  removeAt,
  replaceAt,
  rowsToMapping,
  type MappingColumnRow,
  type MappingRows,
  type MappingSourceRow,
} from '@/lib/recipes'

interface MappingTableProps {
  mapping: Record<string, unknown> | null
  editable: boolean
  hint: string | null
  onMapping: (mapping: Record<string, unknown> | null) => void
}

const EMPTY_COLUMN: MappingColumnRow = { name: '', type: 'str', min: '', max: '', rest: {} }
const EMPTY_SOURCE: MappingSourceRow = { name: '', format: 'table', pairs: [{ from: '', to: '' }], rest: {} }

/** 매핑표를 표로 고친다. 결합 키·공통 컬럼·원천별 컬럼 대응은 표, 단위표·코드표는 JSON 글로 둔다. */
export function MappingTable({ mapping, editable, hint, onMapping }: MappingTableProps) {
  const [rows, setRows] = useState<MappingRows>(() => mappingRows(mapping))
  const [error, setError] = useState<string | null>(null)
  const message = error ?? hint
  const names = rows.columns.map((column) => column.name.trim()).filter(Boolean)

  const update = (patch: Partial<MappingRows>) => {
    const next = { ...rows, ...patch }
    setRows(next)
    const result = rowsToMapping(next)
    setError(result.error)
    if (!result.error) onMapping(result.mapping)
  }
  const setColumn = (index: number, patch: Partial<MappingColumnRow>) =>
    update({ columns: replaceAt(rows.columns, index, { ...rows.columns[index]!, ...patch }) })
  const setSource = (index: number, patch: Partial<MappingSourceRow>) =>
    update({ sources: replaceAt(rows.sources, index, { ...rows.sources[index]!, ...patch }) })

  return (
    <fieldset className="control-group" aria-label="매핑표" disabled={!editable}>
      <legend className="data-subhead">매핑표</legend>

      <label className="control-group" htmlFor="mapping-key">
        결합 키
        <select id="mapping-key" className="model-input" value={rows.key} onChange={(event) => update({ key: event.target.value })}>
          <option value="">선택</option>
          {(names.includes(rows.key) || !rows.key ? names : [rows.key, ...names]).map((name) => (
            <option key={name} value={name}>{name}</option>
          ))}
        </select>
      </label>

      <table className="model-table" aria-label="공통 컬럼">
        <thead>
          <tr><th>공통 컬럼</th><th>형식</th><th>최솟값</th><th>최댓값</th><th /></tr>
        </thead>
        <tbody>
          {rows.columns.map((column, index) => (
            <tr key={index}>
              <td><input className="model-input" aria-label="공통 컬럼 이름" value={column.name} onChange={(event) => setColumn(index, { name: event.target.value })} /></td>
              <td>
                <select className="model-input" aria-label="형식" value={typeIndex(column.type)} onChange={(event) => setColumn(index, { type: MAPPING_COLUMN_TYPES[Number(event.target.value)]!.value })}>
                  {MAPPING_COLUMN_TYPES.map((choice, choiceIndex) => <option key={choice.label} value={String(choiceIndex)}>{choice.label}</option>)}
                </select>
              </td>
              <td><input className="model-input" aria-label="최솟값" inputMode="decimal" value={column.min} onChange={(event) => setColumn(index, { min: event.target.value })} /></td>
              <td><input className="model-input" aria-label="최댓값" inputMode="decimal" value={column.max} onChange={(event) => setColumn(index, { max: event.target.value })} /></td>
              <td><button type="button" className="model-action" onClick={() => update({ columns: removeAt(rows.columns, index) })}>빼기</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      <button type="button" className="model-action" onClick={() => update({ columns: [...rows.columns, EMPTY_COLUMN] })}>공통 컬럼 추가</button>

      {rows.sources.map((source, index) => (
        <div key={index} className="control-group">
          <div className="action-btn-row">
            <input className="model-input" aria-label="원천 이름" placeholder="원천 이름" value={source.name} onChange={(event) => setSource(index, { name: event.target.value })} />
            <select className="model-input" aria-label="원천 형식" value={source.format === 'records' ? '1' : '0'} onChange={(event) => setSource(index, { format: MAPPING_SOURCE_FORMATS[Number(event.target.value)]!.value })}>
              {MAPPING_SOURCE_FORMATS.map((choice, choiceIndex) => <option key={choice.label} value={String(choiceIndex)}>{choice.label}</option>)}
            </select>
            <button type="button" className="model-action" onClick={() => update({ sources: removeAt(rows.sources, index) })}>원천 빼기</button>
          </div>
          <table className="model-table" aria-label="컬럼 대응">
            <thead><tr><th>원천 컬럼</th><th>공통 컬럼</th><th /></tr></thead>
            <tbody>
              {source.pairs.map((pair, pairIndex) => (
                <tr key={pairIndex}>
                  <td><input className="model-input" aria-label="원천 컬럼" value={pair.from} onChange={(event) => setSource(index, { pairs: replaceAt(source.pairs, pairIndex, { ...pair, from: event.target.value }) })} /></td>
                  <td>
                    <select className="model-input" aria-label="공통 컬럼" value={pair.to} onChange={(event) => setSource(index, { pairs: replaceAt(source.pairs, pairIndex, { ...pair, to: event.target.value }) })}>
                      <option value="">선택</option>
                      {(names.includes(pair.to) || !pair.to ? names : [pair.to, ...names]).map((name) => <option key={name} value={name}>{name}</option>)}
                    </select>
                  </td>
                  <td><button type="button" className="model-action" onClick={() => setSource(index, { pairs: removeAt(source.pairs, pairIndex) })}>빼기</button></td>
                </tr>
              ))}
            </tbody>
          </table>
          <button type="button" className="model-action" onClick={() => setSource(index, { pairs: [...source.pairs, { from: '', to: '' }] })}>컬럼 대응 추가</button>
        </div>
      ))}
      <button type="button" className="model-action" onClick={() => update({ sources: [...rows.sources, EMPTY_SOURCE] })}>원천 추가</button>

      <label className="control-group" htmlFor="mapping-units">
        단위표
        <textarea id="mapping-units" className="model-input" rows={3} value={rows.units} onChange={(event) => update({ units: event.target.value })} />
      </label>
      <label className="control-group" htmlFor="mapping-codes">
        코드표
        <textarea id="mapping-codes" className="model-input" rows={3} value={rows.codes} onChange={(event) => update({ codes: event.target.value })} />
      </label>
      {message ? <span className="text-red" role="alert">{message}</span> : null}
    </fieldset>
  )
}

function typeIndex(type: string): string {
  const found = MAPPING_COLUMN_TYPES.findIndex((choice) => choice.value === type)
  return String(found < 0 ? 0 : found)
}
