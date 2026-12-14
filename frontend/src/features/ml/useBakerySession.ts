import {createContext,useContext,useState,useRef,useCallback,useEffect} from 'react';
import type {BakeryReport,PlanResult,CostEstimate,Stamp} from '@/api/bakery';
import {taqamindApi} from '@/api/client';
import {useLiveApi} from '@/app/providers/LiveApiProvider';
const empty={material:'',current:'',residual:'',alternative:'',capacity:'',expense:'',action:''};
export function useDraft(){
 const {session,activeFactoryId,activeOrgId,handleUnauthorized}=useLiveApi();
 const [selection,pick]=useState({model:'',run:''});
 const [values,set]=useState(empty);
 const [note,setNote]=useState('');
 const [cost,setCost]=useState<CostEstimate|null>(null);
 const [answer,setAnswer]=useState<PlanResult|null>(null);
 const [stamp,mark]=useState<Stamp|null>(null);
 const [status,statusSet]=useState<'pending'|'failed'|'saved'|'edited'|''>('');
 useEffect(()=>{
  if(status!=='pending'&&status!=='failed')return;
  const warn=(e:BeforeUnloadEvent)=>{e.preventDefault();e.returnValue=true};
  window.addEventListener('beforeunload',warn);
  return ()=>window.removeEventListener('beforeunload',warn);
 },[status]);
 const state=useRef({run:'',revision:0,pending:false,latest:''});
 function choose(model:string,run:string){
  if(selection.model===model&&selection.run===run)return;
  state.current={run,revision:0,pending:false,latest:''};
  mark(null);statusSet('');setNote('');setCost(null);setAnswer(null);set(empty);pick({model,run});
 }
 const restore=useCallback((d:BakeryReport)=>{
  const s=d.can_plan?d.saved:null;
  const run=d.prediction??'';
  const old=state.current;
  if(d.can_plan&&old.run===run&&(old.pending||old.revision>0&&old.revision>=(s?.revision??0)))return;
  state.current={run,revision:s?.revision??0,pending:false,latest:s?.note??''};
  pick({model:d.selected??'',run});
  mark(s);statusSet(s?'saved':'');setNote(s?.note??'');
  setCost(s?.cost??null);setAnswer(s?.decision??null);
  set({...empty,...s?.rates,...s?.options});
 },[]);
 function record(s:Stamp){
  state.current.revision=s.revision;mark(s);statusSet('saved');
 }
 function editNote(value:string){
  if(!session||!activeOrgId||!activeFactoryId||!answer||selection.run!==answer.prediction)return;
  setNote(value);statusSet('pending');
  const q=state.current;
  q.latest=value;
  if(q.pending)return;
  q.pending=true;
  const send=async()=>{
   const sent=q.latest;
   try{
    const s=await taqamindApi.reviewNote(activeOrgId,activeFactoryId,selection.model,selection.run,session.csrf_token,sent,handleUnauthorized,q.revision);
    if(q!==state.current)return;
    q.revision=s.revision;mark(s);
    if(q.latest!==sent){setTimeout(send,300);return}
    q.pending=false;statusSet('saved');
   }catch{if(q===state.current)statusSet('failed');q.pending=false}
  };
  setTimeout(send,300);
 }
 return {note,setNote,editNote,selection,choose,values,set,cost,setCost,answer,setAnswer,restore,stamp,status,record,edited:()=>statusSet('edited')};
}
export const Context=createContext<ReturnType<typeof useDraft>|null>(null);
export function useBakerySession(){return useContext(Context)}

/** Keep absent measurements distinct from zero across workspace panels. */
export function formatBakeryNumber(x:number|null|undefined,places=3) {
  return x==null?'—':x.toLocaleString('en-US',{maximumFractionDigits:places});
}
