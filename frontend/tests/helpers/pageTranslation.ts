/** Does to `root` what a browser's page translation does: swaps each text node for `<font>` wrappers */
export const translatePage = (root: Element) => {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
  const texts: Text[] = []
  while (walker.nextNode()) texts.push(walker.currentNode as Text)
  for (const text of texts) {
    // Translated text is left alone, as is the whitespace between elements
    if (!text.data.trim() || text.parentElement?.closest('font')) continue
    const outer = document.createElement('font')
    outer.appendChild(document.createElement('font')).textContent = `[${text.data}]`
    text.replaceWith(outer)
  }
}
