import { useEffect, useState } from 'react'
import { api, errorMessage } from '../../lib/api'
import type { Artifact } from '../../lib/types'

export const TEXT_ARTIFACT_RE = /\.(py|ts|tsx|js|jsx|mjs|cjs|md|json|txt|yml|yaml|toml|ini|css|scss|less|html|htm|rs|go|java|c|h|cpp|hpp|cs|sql|sh|bash|ps1|xml|cfg)$/i
export const BINARY_ARTIFACT_RE = /\.(png|jpe?g|gif|webp|ico|bmp|pdf|zip|gz|7z|exe|dll|so|dylib|woff2?|ttf|otf|mp4|mp3|wav)$/i

export function isProbablyBinary(path: string): boolean {
  return BINARY_ARTIFACT_RE.test(path)
}

/**
 * Loads the text content of an artifact through the backend content endpoint.
 * Returns `{ loading, error, text }`; never fabricates content — binary or oversized artifacts
 * come back with an explicit error message.
 */
export function useArtifactContent(artifact: Artifact | null | undefined, maxBytes = 600_000) {
  const [state, setState] = useState<{ loading: boolean; error: string | null; text: string }>({
    loading: false,
    error: null,
    text: '',
  })

  useEffect(() => {
    if (!artifact) {
      setState({ loading: false, error: null, text: '' })
      return
    }
    if (isProbablyBinary(artifact.path)) {
      setState({ loading: false, error: '二进制文件不支持文本预览', text: '' })
      return
    }
    let cancelled = false
    setState({ loading: true, error: null, text: '' })
    void api
      .artifactContent(artifact.id)
      .then(async ({ blob, contentType }) => {
        if (cancelled) return
        if (blob.size > maxBytes) {
          setState({ loading: false, error: `文件过大（${Math.round(blob.size / 1024)} KB），已跳过加载`, text: '' })
          return
        }
        const isText = contentType.includes('text') || /json|javascript|xml|yaml|toml/i.test(contentType)
        const text = isText || !contentType ? await blob.text() : await blob.text()
        if (!cancelled) setState({ loading: false, error: null, text })
      })
      .catch((err) => {
        if (!cancelled) setState({ loading: false, error: errorMessage(err), text: '' })
      })
    return () => {
      cancelled = true
    }
  }, [artifact, maxBytes])

  return state
}
