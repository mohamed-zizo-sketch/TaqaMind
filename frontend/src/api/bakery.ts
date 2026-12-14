export interface Stamp {revision:number;saved_at:string}
export interface BakeryReport {
  history:NonNullable<BakeryReport['saved']>[];
  saved:(Stamp & {rates:Pick<PlanInput,'material'|'current'>;options:PlanInput|null;decision:PlanResult|null;cost:CostEstimate;note:string})|null;
  can_plan:boolean;
  can_run: boolean;
  can_review: boolean;
  selected: string | null;
  versions: {id:string;number:number;active:boolean;reviewable:boolean}[];
  counts: number[];
  metrics: Record<string,number|null>;
  baseline: Record<string,number|null>;
  prediction: string|null;
  runs: {id:string;issued:string;count:number}[];
  rows: {label:string;raw:number|null;minutes:number|null;temperature:number|null;line:string;product:string;peers:number;medians:number[];new_observation:boolean;estimate:number|null;historical:number|null;planned:number|null;status:string}[];
}

export interface PlanInput {material:string;current:string;alternative:string;residual:string;expense:string;capacity:string;action:string;hypothetical:true}
export interface PlanResult {prediction:string;status:'review_only';kg:string;baseline:string;proposed:string;saving:string;prevention_effect:string;routing_effect:string;alternative_kg:string;normal_kg:string;dependency:string;comparison:string}
export interface CostEstimate {prediction:string;kg:string;material:string;handling:string;total:string}
