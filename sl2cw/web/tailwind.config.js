/** @type {import('tailwindcss').Config} */
export default {
  content: ['./src/**/*.{ts,tsx}', './index.html'],
  theme: {
    extend: {
      colors: {
        // AWS 2026 brand palette — extracted from the style guide gradients
        aws: {
          purple: '#7B61FF',
          violet: '#9B6DFF',
          blue: '#4DA6FF',
          cyan: '#00D4AA',
          teal: '#00C9B7',
          green: '#44E55E',
          lime: '#B8FF3D',
          pink: '#FF6EE6',
          magenta: '#D946EF',
          orange: '#FF8C42',
          // Neutrals
          ink: '#16191F',
          slate: '#232F3E',
          ash: '#545B64',
          cloud: '#F2F3F3',
          mist: '#FAFAFA',
        },
      },
      backgroundImage: {
        'aws-gradient-1': 'linear-gradient(135deg, #E8DFFF 0%, #B8C4FF 30%, #7BB8FF 60%, #4DE8D0 100%)',
        'aws-gradient-2': 'linear-gradient(135deg, #D0FFE0 0%, #44E55E 30%, #7B61FF 70%, #B8C4FF 100%)',
        'aws-gradient-3': 'linear-gradient(135deg, #FFE0F0 0%, #FF6EE6 30%, #B8FF3D 70%, #FFE0A0 100%)',
        'aws-gradient-header': 'linear-gradient(135deg, #232F3E 0%, #3B2667 50%, #2D4A7A 100%)',
        'aws-gradient-card': 'linear-gradient(135deg, #F8F6FF 0%, #F0F4FF 50%, #E8FFFE 100%)',
      },
      fontFamily: {
        sans: ['"Amazon Ember"', 'system-ui', '-apple-system', 'sans-serif'],
        mono: ['"JetBrains Mono"', '"Fira Code"', 'monospace'],
      },
      borderRadius: {
        '2xl': '1rem',
        '3xl': '1.5rem',
      },
      boxShadow: {
        'aws': '0 1px 3px 0 rgba(0, 0, 0, 0.04), 0 1px 2px -1px rgba(0, 0, 0, 0.04)',
        'aws-md': '0 4px 6px -1px rgba(0, 0, 0, 0.05), 0 2px 4px -2px rgba(0, 0, 0, 0.03)',
        'aws-lg': '0 10px 15px -3px rgba(0, 0, 0, 0.05), 0 4px 6px -4px rgba(0, 0, 0, 0.03)',
      },
    },
  },
  plugins: [],
}
