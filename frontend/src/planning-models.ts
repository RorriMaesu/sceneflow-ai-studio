export interface LanguageModel {
  name: string;
  capabilities: string[];
  remote_host?: string;
  remote_model?: string;
}

export function eligiblePlanningModels(models: LanguageModel[]): LanguageModel[] {
  return models.filter(model => model.capabilities?.includes("completion") &&
    !model.remote_host && !model.remote_model && !model.name.endsWith("-cloud") && !model.name.includes(":cloud"));
}

export function selectPlanningModel(models: LanguageModel[], preferred: string): string {
  return models.find(model => model.name === preferred)?.name || models[0]?.name || "";
}
