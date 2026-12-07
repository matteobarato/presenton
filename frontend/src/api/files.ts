import { requestJson } from './client'

/** Accepted attachment types and limits (mirrors the old SupportingDoc). */
export const MAX_FILES = 8
export const ALLOWED_EXTENSIONS = [
  '.pdf', '.txt', '.doc', '.docx', '.docm', '.odt', '.rtf',
  '.ppt', '.pptx', '.pptm', '.odp', '.xls', '.xlsx', '.xlsm',
  '.ods', '.csv', '.tsv', '.jpg', '.jpeg', '.png', '.gif',
  '.bmp', '.tiff', '.webp',
] as const

/** `POST files/upload` (multipart, field `files`). Resolves to the stored file references. */
export function uploadFiles(files: File[]): Promise<unknown[]> {
  const body = new FormData()
  for (const file of files) body.append('files', file)
  return requestJson<unknown[]>('/api/v1/ppt/files/upload', { method: 'POST', body })
}

/** `POST files/decompose`; resolves to the extracted documents and their original names. */
export async function decomposeFileReferences(documents: unknown[], language: string) {
  const response = await requestJson<unknown>('/api/v1/ppt/files/decompose', {
    method: 'POST',
    body: JSON.stringify({ file_paths: documents, language: language || null }),
  })
  if (!Array.isArray(response)) return []
  return response.flat().flatMap((entry: unknown) => {
    if (!entry || typeof entry !== 'object' || !('file_path' in entry) || typeof entry.file_path !== 'string') return []
    const name = 'name' in entry && typeof entry.name === 'string' ? entry.name : ''
    return [{ file_path: entry.file_path, name }]
  })
}

export async function decomposeFiles(documents: unknown[], language: string): Promise<string[]> {
  return (await decomposeFileReferences(documents, language)).map((file) => file.file_path)
}
