// Some engines require @font-face on the document for text in shadow roots.
const registered = new Map<string, { style: HTMLStyleElement; users: number }>()

export function registerDocumentFonts(css: string): (() => void) | undefined {
  if (!css || typeof document === 'undefined') return
  let entry = registered.get(css)
  if (!entry) {
    const style = document.createElement('style')
    style.dataset.slideFontFaces = 'true'
    style.textContent = css
    document.head.appendChild(style)
    entry = { style, users: 0 }
    registered.set(css, entry)
  }
  entry.users++
  return () => {
    if (--entry.users === 0) {
      entry.style.remove()
      registered.delete(css)
    }
  }
}
