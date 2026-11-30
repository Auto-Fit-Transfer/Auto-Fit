import { Dimensions } from 'react-native';

// A wide window (the web, a tablet): screens keep a phone's width in the middle. A phone uses its whole width.
export const WIDE = Dimensions.get('window').width >= 600;
