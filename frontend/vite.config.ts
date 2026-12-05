import react from '@vitejs/plugin-react' // плагин React: понимает JSX и обновляет страницу без перезагрузки
import { defineConfig } from 'vite' // помощник, который подсказывает поля настройки

// Настройка Vite: https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1', // слушаем IPv4: по умолчанию Vite берёт только [::1], а Яндекс Браузер туда не ходит
    port: 5173, // постоянный порт
    strictPort: true, // если 5173 занят, ошибка вместо тихого перехода на 5174
    proxy: {
      // всё, что начинается с /api, пересылаем на FastAPI, поэтому CORS не нужен
      '/api': {
        target: 'http://127.0.0.1:8000', // адрес нашего бэкенда (uvicorn или Docker)
        proxyTimeout: 120_000, // ждём ответ до 120 с: анализ сайта может идти до ~90 с
      },
    },
  },
})