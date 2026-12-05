import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'

async function loadDemo() {
  const params = new URLSearchParams(window.location.search)
  if (import.meta.env.DEV && params.has('demo')) {
    const { demoDocuments, demoMessages, loadDemoDocument } = await import('./dev/demo')
    const doc = params.get('doc')
    const page = params.get('page')
    const target = doc
      ? { source: doc, page: page ? Number(page) : null, section: params.get('section') }
      : null
    const refs = demoMessages.flatMap((message) => message.sources)
    return {
      documents: demoDocuments,
      messages: demoMessages,
      loadDocument: loadDemoDocument,
      view: doc ? { name: doc, target, refs: target && (target.page !== null || target.section !== null) ? refs : [] } : undefined,
    }
  }
  return undefined
}

void loadDemo().then((demo) => {
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <App demo={demo} />
    </StrictMode>,
  )
})
