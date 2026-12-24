# Disable debug packages as we're packaging precompiled binaries
%global debug_package %{nil}
%undefine __brp_check_rpaths

# Exclude private shared libraries from being registered as provides or requirements
%global __provides_exclude_from ^/opt/antigravity2-Linux/.*\\.so.*$
%global __requires_exclude_from ^/opt/antigravity2-Linux/.*\\.so.*$
%global __requires_exclude ^(libffmpeg\\.so|/usr/bin/node)


Name:           antigravity2
Version:        2.43.1
Release:        1%{?dist}
Summary:        Antigravity 2.0 Desktop Application

License:        Proprietary (Google Terms of Service)
URL:            https://antigravity.google/download
ExclusiveArch:  x86_64 aarch64

Source0:        https://storage.googleapis.com/antigravity-public/antigravity-hub/2.43.1-4643048328658944/linux-x64/Antigravity.tar.gz#/Antigravity-x64.tar.gz
Source1:        https://storage.googleapis.com/antigravity-public/antigravity-hub/2.43.1-4643048328658944/linux-arm/Antigravity.tar.gz#/Antigravity-arm64.tar.gz
Source2:        antigravity2.desktop
Source3:        antigravity.png

BuildRequires:  tar
BuildRequires:  gzip

%description
Antigravity 2.0 desktop application repackaged for Fedora.
Experience liftoff.

%prep
%setup -c -T
%ifarch x86_64
tar -xzf %{SOURCE0}
mv Antigravity-x64 %{name}-Linux
%endif
%ifarch aarch64
tar -xzf %{SOURCE1}
mv Antigravity-arm64 %{name}-Linux
%endif

# Rename the internal executable to prevent conflict with v1.0
mv %{name}-Linux/antigravity %{name}-Linux/%{name}

%build
# No build steps needed for repackaged binaries

%install
mkdir -p %{buildroot}/opt
mv %{name}-Linux %{buildroot}/opt/%{name}-Linux

# Write version file
echo "%{version}" > %{buildroot}/opt/%{name}-Linux/version.txt

# Ensure executable permission
chmod +x %{buildroot}/opt/%{name}-Linux/%{name}

# Create symlink in /usr/bin
mkdir -p %{buildroot}%{_bindir}
ln -s /opt/%{name}-Linux/%{name} %{buildroot}%{_bindir}/%{name}

# Install desktop file
mkdir -p %{buildroot}%{_datadir}/applications
install -m 644 %{SOURCE2} %{buildroot}%{_datadir}/applications/%{name}.desktop

# Install icon
mkdir -p %{buildroot}%{_datadir}/icons/hicolor/512x512/apps
install -m 644 %{SOURCE3} %{buildroot}%{_datadir}/icons/hicolor/512x512/apps/%{name}.png

%post
/usr/bin/update-desktop-database &> /dev/null || :
/usr/bin/gtk-update-icon-cache %{_datadir}/icons/hicolor &> /dev/null || :

%postun
/usr/bin/update-desktop-database &> /dev/null || :
/usr/bin/gtk-update-icon-cache %{_datadir}/icons/hicolor &> /dev/null || :

%files
/opt/%{name}-Linux/
%{_bindir}/%{name}
%{_datadir}/applications/%{name}.desktop
%{_datadir}/icons/hicolor/512x512/apps/%{name}.png

%changelog
* Thu Dec 24 2026 github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com> - 2.43.1-1
- Update to version 2.43.1 with new GCS download URLs

* Wed Dec 23 2026 github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com> - 2.43.0-1
- Update to version 2.43.0 with new GCS download URLs

* Fri Dec 18 2026 github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com> - 2.42.0-1
- Update to version 2.42.0 with new GCS download URLs

* Thu Dec 17 2026 github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com> - 2.41.2-1
- Update to version 2.41.2 with new GCS download URLs

* Tue Dec 15 2026 github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com> - 2.41.1-1
- Update to version 2.41.1 with new GCS download URLs

* Sat Dec 12 2026 github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com> - 2.40.0-1
- Update to version 2.40.0 with new GCS download URLs

* Tue Dec 08 2026 github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com> - 2.39.0-1
- Update to version 2.39.0 with new GCS download URLs

* Fri Dec 04 2026 github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com> - 2.38.0-1
- Update to version 2.38.0 with new GCS download URLs

* Tue Dec 01 2026 github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com> - 2.37.0-1
- Update to version 2.37.0 with new GCS download URLs

* Sat Nov 28 2026 github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com> - 2.36.0-1
- Update to version 2.36.0 with new GCS download URLs

* Wed Nov 25 2026 github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com> - 2.35.1-1
- Update to version 2.35.1 with new GCS download URLs

* Tue Nov 24 2026 github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com> - 2.35.0-1
- Update to version 2.35.0 with new GCS download URLs

* Mon Nov 23 2026 github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com> - 2.34.0-1
- Update to version 2.34.0 with new GCS download URLs

* Wed Nov 18 2026 github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com> - 2.33.0-1
- Update to version 2.33.0 with new GCS download URLs

* Tue Nov 17 2026 github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com> - 2.32.2-1
- Update to version 2.32.2 with new GCS download URLs

* Sat Nov 14 2026 github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com> - 2.32.1-1
- Update to version 2.32.1 with new GCS download URLs

* Thu Nov 12 2026 github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com> - 2.31.2-1
- Update to version 2.31.2 with new GCS download URLs

* Wed Nov 11 2026 github-actions[bot] <actions@github.com> - 2.31.1-1
- Update to version 2.31.1 with new GCS download URLs

* Tue Nov 10 2026 github-actions[bot] <actions@github.com> - 2.31.0-1
- Update to version 2.31.0 with new GCS download URLs

* Mon Nov 09 2026 apicalshark <dennyxbox890@gmail.com> - 2.29.1-1
- Update to version 2.29.1 with new GCS download URLs

* Wed Nov 04 2026 apicalshark <dennyxbox890@gmail.com> - 2.29.0-1
- Update to version 2.29.0 with new GCS download URLs

* Sun Nov 01 2026 apicalshark <dennyxbox890@gmail.com> - 2.28.2-1
- Update to version 2.28.2 with new GCS download URLs

* Sat Oct 24 2026 apicalshark <dennyxbox890@gmail.com> - 2.26.0-1
- Update to version 2.26.0 with new GCS download URLs

* Tue Oct 13 2026 Roberto Garcia <jrobertogarcia16@gmail.com> - 2.23.0-1
- Update to version 2.23.0 with new GCS download URLs

* Wed Sep 23 2026 Roberto Garcia <jrobertogarcia16@gmail.com> - 2.17.0-1
- Update to version 2.17.0 with new GCS download URLs

* Sat Sep 19 2026 Umer Niazi <umer.niazi@proton.me> - 2.15.0-1
- Update to version 2.15.0 with new GCS download URLs

* Tue Sep 15 2026 Roberto Garcia <jrobertogarcia16@gmail.com> - 2.14.0-1
- Update to version 2.14.0 with new GCS download URLs

* Sat Sep 12 2026 Umer Niazi <umer.niazi@proton.me> - 2.13.0-1
- Update to version 2.13.0 with new GCS download URLs

* Thu Sep 10 2026 Umer Niazi <umer.niazi@proton.me> - 2.12.2-1
- Update to version 2.12.2 with new GCS download URLs

* Thu Sep 03 2026 Umer Khan Niazi <umer.niazi@proton.me> - 2.12.0-1
- Update to version 2.12.0 with new GCS download URLs

* Sat Aug 29 2026 Roberto Garcia <jrobertogarcia16@gmail.com> - 2.11.0-1
- Update to version 2.11.0 with new GCS download URLs

* Sat Aug 22 2026 pjv <ezelspinguin@gmail.com> - 2.9.1-1
- Update to version 2.9.1 with new GCS download URLs

* Fri Aug 14 2026 pjv <ezelspinguin@gmail.com> - 2.8.1-1
- Update to version 2.8.1 with new GCS download URLs

* Sun Jul 26 2026 Roberto Garcia <jrobertogarcia16@gmail.com> - 2.4.2-1
- Update to version 2.4.2 with new GCS download URLs

* Tue Jul 07 2026 Rajeev RK <rajeevrk@xlncenterprises.com> - 2.2.1-1
- Update to version 2.2.1 with new GCS download URLs

* Sun Jun 21 2026 Roberto Garcia <jrobertogarcia16@gmail.com> - 2.1.4-1
- Update to version 2.1.4 with new GCS download URLs

* Thu Jun 04 2026 Roberto Garcia <jrobertogarcia16@gmail.com> - 2.0.11-1
- Update to version 2.0.11 with new GCS download URLs

* Thu May 28 2026 Roberto Garcia <jrobertogarcia16@gmail.com> - 2.0.10-1
- Various reliability and usability improvements
- Fix G1 credit bug

* Fri May 22 2026 Roberto Garcia <jrobertogarcia16@gmail.com> - 2.0.6-1
- Add an install IDE button if Antigravity IDE is not installed
- Add an open IDE button if Antigravity IDE is installed

* Tue May 19 2026 Roberto Garcia <jrobertogarcia16@gmail.com> - 2.0.1-1
- Fix project migration issues for projects with CJK characters in their titles
- Fix issue causing duplicate projects when importing from Antigravity 1.0
- Resolve issue where Google One credits were not being applied or utilized
