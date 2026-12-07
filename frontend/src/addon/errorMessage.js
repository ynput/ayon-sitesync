export const formatErrorMessage = (error) => {
  const message = error?.response?.data?.detail || error?.message || 'Unknown error'
  return typeof message === 'object' ? JSON.stringify(message) : String(message)
}
