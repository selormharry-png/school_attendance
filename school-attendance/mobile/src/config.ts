// The address of the school's server. Set it when building the app:
//   EXPO_PUBLIC_API_URL=https://attendance.yourschool.edu.gh npx expo start
// The default reaches a server running on the same computer from the Android emulator.
export const API_URL: string = process.env.EXPO_PUBLIC_API_URL ?? 'http://10.0.2.2:8000';
