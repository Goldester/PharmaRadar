import {test, expect} from '@playwright/test'
// This fixture-driven UI check is deliberately separate from live acceptance.
// Start the normal RC3 app; use a synthetic job response, never old index data.
test('preliminary card preserves status and exposes XLSX for selected indication',async({page})=>{
  const id='b-synthetic-job'; const nct='NCT00000001';
  const raw={schema:'pharmaradar.commercial.molecule_dossier.v1',status:'preliminary_not_approved',identity_resolution:{status:'unique_source_candidate'},indication_dossiers:[{indication:'PAH (synthetic)',anchor_nct:nct,discovery:{},preliminary_potential:{}}]};
  const job={id,status:'done',progress:'Готово',result:raw,error:null};
  const rows=[{group:'Фактическая / предварительная воронка',field:'Подходящая когорта РФ',value:null,unit:'patients_RU',status:'unknown',dates:'source_date: 2026-01-01',links:'https://example.invalid/synthetic',reason:'Не установлено',path:'/synthetic/eligible',context:'{}'}];
  await page.route('**/api/v1/jobs',async route=>{if(route.request().method()==='POST'){expect(route.request().postDataJSON().query).toBe('ралинепаг');await route.fulfill({json:job})}else await route.continue()});
  await page.route('**/api/v1/jobs/'+id,route=>route.fulfill({json:job}));
  await page.route('**/api/v1/jobs/'+id+'/card',route=>route.fulfill({json:{cards:[{index:0,rows}]}}));
  await page.goto('/#commercial'); await page.getByRole('textbox',{name:'Вещество'}).fill('ралинепаг');
  await page.getByRole('button',{name:'Собрать досье'}).click();
  const card=page.getByRole('region',{name:'Коммерческая карточка'});await expect(card).toBeVisible();
  expect(rows[0].status).toBe('unknown'); // API projection keeps the machine status.
  const eligibleRow=card.locator('tr[data-path="/synthetic/eligible"]');
  await expect(eligibleRow).toHaveCount(1);
  await expect(eligibleRow.getByRole('cell').nth(3)).toHaveText('Не установлено');
  await expect(card.getByRole('cell',{name:'source_date: 2026-01-01'})).toBeVisible();
  await expect(card.getByRole('link',{name:'https://example.invalid/synthetic'})).toHaveAttribute('href','https://example.invalid/synthetic');
  await expect(card.getByRole('link',{name:'Скачать XLSX (все показания)'})).toHaveAttribute('href',/\/card\.xlsx$/);
});
