export const APP_LOGO = '/logo-transparent-bg.png'

// Explicit height classes per size so callers never fight the default `h-10`
// in className order (Tailwind emits h-5 before h-10, so a passed "h-5" loses).
const LOGO_SIZES = {
  xs: 'h-5',
  sm: 'h-6',
  md: 'h-8',
  lg: 'h-10',
  xl: 'h-12',
}

export default function BrandLogo({ compact = false, size, className = '' }) {
  const height = LOGO_SIZES[size] || 'h-10'
  return (
    <img
      src={APP_LOGO}
      alt="Hertex ERP"
      className={
        compact
          ? `h-8 w-8 shrink-0 object-contain ${className}`
          : `${height} w-auto max-w-[160px] shrink-0 object-contain ${className}`
      }
    />
  )
}
