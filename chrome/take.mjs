// One pending take. Persist only the audio and counters, never tab IDs, page
// titles, URLs, stream IDs or browsing history. Data and counters commit together.
export const limit = 256 * 1024 * 1024
let connection
function open() {
  if (!connection) connection = new Promise((resolve,reject) => {
    const request = indexedDB.open('local-take',1)
    request.onupgradeneeded = () => {
      request.result.createObjectStore('meta')
      request.result.createObjectStore('parts')
    }
    request.onerror = () => reject(request.error)
    request.onsuccess = () => resolve(request.result)
  })
  return connection
}
async function transaction(writable, action) {
  const db = await open()
  return new Promise((resolve,reject) => {
    const tx = db.transaction(['meta','parts'],writable ? 'readwrite' : 'readonly')
    const meta = tx.objectStore('meta'), parts = tx.objectStore('parts')
    const request = meta.get('pending')
    let result
    tx.oncomplete = () => resolve(result)
    tx.onabort = () => reject(tx.error || Error('录音已变化'))
    request.onsuccess = () => {
      try {
        action(request.result,meta,parts,value => {result = value},() => tx.abort())
      } catch {tx.abort()}
    }
  })
}
export function current() {
  return transaction(false,(row,meta,parts,done) => done(row))
}
export function begin(row) {
  return transaction(true,(old,meta,parts,done,abort) => {
    if (old) return abort()
    parts.clear()
    meta.add(row,'pending')
  })
}
export function append(id,blob,elapsed) {
  return transaction(true,(row,meta,parts,done,abort) => {
    if (row?.id !== id || row.reason || !blob.size || row.bytes + blob.size > limit) return abort()
    parts.add(blob,row.count++)
    row.elapsed = elapsed
    row.bytes += blob.size
    meta.put(row,'pending')
    done(row)
  })
}
export function finish(id,reason,elapsed) {
  return transaction(true,(row,meta,parts,done,abort) => {
    if (row?.id !== id || row.reason) return abort()
    meta.put({...row,reason,elapsed},'pending')
  })
}
export function discard(id) {
  return transaction(true,(row,meta,parts,done,abort) => {
    if (row?.id !== id) return abort()
    parts.clear()
    meta.clear()
  })
}
export function listen(id) {
  return transaction(false,(row,meta,parts,done,abort) => {
    if (row?.id !== id || !row.bytes || row.bytes > limit) return abort()
    const all = parts.getAll()
    all.onsuccess = () => {
      const file = new Blob(all.result,{type:'audio/webm;codecs=opus'})
      if (file.size !== row.bytes || all.result.length !== row.count) return abort()
      done(file)
    }
  })
}
