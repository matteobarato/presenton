import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import { setUnauthorizedHandler } from './api/client'
import { aiActivityScope, setAiActivityScope } from './api/aiActivity'
import { useSessionStore } from './stores/session'
import { installQuery } from './api/query'
import { installGuards, installUnauthorizedRedirect, router } from './router'
import { initTheme } from './composables/useTheme'
import { i18n, setUiLocale } from './i18n'
import './styles/base.css'

initTheme()
setUiLocale(i18n.global.locale.value as 'en' | 'it')

const app = createApp(App)
const pinia = createPinia()
app.use(pinia)
const session = useSessionStore(pinia)
setAiActivityScope(() => aiActivityScope(session.user))
app.use(i18n)
installQuery(app)
installGuards(router)
setUnauthorizedHandler(installUnauthorizedRedirect(router))
app.use(router)
app.mount('#app')
