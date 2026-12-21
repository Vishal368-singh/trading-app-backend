import { provideHttpClient } from '@angular/common/http';
import { provideAppInitializer, inject } from '@angular/core';
import { bootstrapApplication } from '@angular/platform-browser';
import { AppComponent } from './app/app.component';
import { AdminApi } from './app/admin-api.service';

bootstrapApplication(AppComponent, {
  providers: [
    provideHttpClient(),
    provideAppInitializer(() => inject(AdminApi).loadRuntimeConfig()),
  ],
}).catch((error: unknown) => console.error(error));
