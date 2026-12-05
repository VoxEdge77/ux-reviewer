import '@fontsource-variable/inter' // шрифт Inter (вариативный), файлы лежат в пакете
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'

const root = document.getElementById('root')
if (!root) throw new Error('В index.html нет элемента #root')

createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
