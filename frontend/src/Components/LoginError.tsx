interface LoginErrorProps {
  error: string;
  onRetry: () => void;
}

const LoginError = ({ error, onRetry }: LoginErrorProps) => {
  return (
    <div className="flex items-center justify-center h-screen bg-gray-50">
      <div className="p-8 bg-white text-gray-800 rounded-xl border border-gray-300 shadow-md">
        <h1 className="text-2xl mb-4 text-red-500">Login Failed</h1>
        <p>{error}</p>
        <button
          className="mt-4 px-4 py-2 bg-blue-600 hover:bg-blue-700 rounded-md text-white"
          onClick={onRetry}
        >
          Retry Login
        </button>
      </div>
    </div>
  );
};

export default LoginError;