import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import './index.css'
import AppRoutes from './AppRoutes.jsx'
import AuthProvider from './auth/AuthProvider.jsx'
import { DatasetProvider } from './dataset/DatasetContext.jsx'

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <DatasetProvider>
          <AppRoutes />
        </DatasetProvider>
      </AuthProvider>
    </BrowserRouter>
  </StrictMode>,
)
