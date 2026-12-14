import type {ReactNode} from 'react';
import {Context,useDraft} from './useBakerySession';
export function BakerySession({children}:{children:ReactNode}){
 return <Context.Provider value={useDraft()}>{children}</Context.Provider>
}
