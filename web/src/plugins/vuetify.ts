import 'vuetify/styles'
import { createVuetify } from 'vuetify'
import * as components from 'vuetify/components'
import * as directives from 'vuetify/directives'
import '@mdi/font/css/materialdesignicons.css'

export default createVuetify({
  components,
  directives,
  icons: {
    defaultSet: 'mdi',
  },
  theme: {
    defaultTheme: 'mpdark',
    themes: {
      mpdark: {
        dark: true,
        colors: {
          background: '#121212',
          surface: '#1b1b1d',
          'surface-variant': '#242428',
          'on-surface': '#e6e6e8',
          primary: '#5b8def',
          secondary: '#8a7cff',
          success: '#3fb950',
          warning: '#d29922',
          error: '#f85149',
          info: '#58a6ff',
        },
      },
    },
  },
})
