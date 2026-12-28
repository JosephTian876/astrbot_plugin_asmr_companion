# Third-Party Notices & Attributions

`astrbot_plugin_asmr_companion`（「陪伴ASMR」）is licensed under the MIT License (see `LICENSE`), and includes the following third-party acoustic dataset under its respective open-source license:

---

## 1. SADIE II Database — Subject D1 (Neumann KU100) HRIRs

- **Asset File**: `asmr_companion/assets/ku100_hrir_3d_48k.npz`
- **Copyright**: Copyright 2018, University of York
- **Organization**: AudioLab, Department of Electronic Engineering, University of York, United Kingdom
- **License**: Apache License, Version 2.0 (`Apache-2.0`)
- **Upstream Dataset**: SADIE II (Spatial Audio for Domestic Interactive Entertainment) Database — Subject `D1` (Neumann KU100 dummy head), `D1_48K_24bit_256tap_FIR_SOFA.sofa`
- **Upstream References & Mirrors**:
  - Official Project Page: https://www.york.ac.uk/sadie-project/database.html
  - Zenodo Archive: https://zenodo.org/records/12092466 (`D1_HRIR_SOFA.zip`)
  - AES69 SOFA Repository Mirror: https://www.sofacoustics.org/data/database/sadie/D1_48K_24bit_256tap_FIR_SOFA.sofa
  - Source `.sofa` SHA-256: `e6c72a84dd947b5ef75438ab96a9c2a32ed10f033472b9c4c11a49aff00a8a31`
- **Academic Citation**:
  > Armstrong, C., Thresh, L., Murphy, D., & Kearney, G. (2018). *A Perceptual Evaluation of Individual and Non-Individual HRTFs: A Case Study of the SADIE II Database*. Applied Sciences, 8(11), 2029. https://doi.org/10.3390/app8112029
- **Modifications Notice (Apache-2.0 Section 4(b))**:
  - Extracted 504 directly measured 48 kHz 256-tap stereo HRIR impulse responses across 7 measured elevation rings (`-45°`, `-30°`, `-15°`, `0°`, `+15°`, `+30°`, `+45°`) and 72 measured azimuths (`5°` spacing around `360°`, measurement distance `1.2 m`) from `D1_48K_24bit_256tap_FIR_SOFA.sofa` into a lossless `float32` compressed NumPy `.npz` archive (`asmr_companion/assets/ku100_hrir_3d_48k.npz`).
  - Re-indexed azimuth coordinates from SOFA counter-clockwise `[0°, 360°)` to signed convention (`0°` front, `-90°` left ear, `+90°` right ear, `-180°` rear) without modifying the underlying impulse response samples.

### Apache License, Version 2.0

```text
                                 Apache License
                           Version 2.0, January 2004
                        http://www.apache.org/licenses/

   TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION

   1. Definitions.

      "License" shall mean the terms and conditions for use, reproduction,
      and distribution as defined by Sections 1 through 9 of this document.

      "Licensor" shall mean the copyright owner or entity authorized by
      the copyright owner that is granting the License.

      "Legal Entity" shall mean the union of the acting entity and all
      other entities that control, are controlled by, or are under common
      control with that entity. For the purposes of this definition,
      "control" means (i) the power, direct or indirect, to cause the
      direction or management of such entity, whether by contract or
      otherwise, or (ii) ownership of fifty percent (50%) or more of the
      outstanding shares, or (iii) beneficial ownership of such entity.

      "You" (or "Your") shall mean an individual or Legal Entity
      exercising permissions granted by this License.

      "Source" form shall mean the preferred form for making modifications,
      including but not limited to software source code, documentation
      source, and configuration files.

      "Object" form shall mean any form resulting from mechanical
      transformation or translation of a Source form, including but
      not limited to compiled object code, generated documentation,
      and conversions to other media types.

      "Work" shall mean the work of authorship, whether in Source or
      Object form, made available under the License, as indicated by a
      copyright notice that is included in or attached to the work
      (an example is provided in the Appendix below).

      "Derivative Works" shall mean any work, whether in Source or Object
      form, that is based on (or derived from) the Work and for which the
      editorial revisions, annotations, elaborations, or other modifications
      represent, as a whole, an original work of authorship. For the purposes
      of this License, Derivative Works shall not include works that remain
      separable from, or merely link (or bind by name) to the interfaces of,
      the Work and Derivative Works thereof.

      "Contribution" shall mean any work of authorship, including
      the original version of the Work and any modifications or additions
      to that Work or Derivative Works thereof, that is intentionally
      submitted to Licensor for inclusion in the Work by the copyright owner
      or by an individual or Legal Entity authorized to submit on behalf of
      the copyright owner. For the purposes of this definition, "submitted"
      means any form of electronic, verbal, or written communication sent
      to the Licensor or its representatives, including but not limited to
      communication on electronic mailing lists, source code control systems,
      and issue tracking systems that are managed by, or on behalf of, the
      Licensor for the purpose of discussing and improving the Work, but
      excluding communication that is conspicuously marked or otherwise
      designated in writing by the copyright owner as "Not a Contribution."

      "Contributor" shall mean Licensor and any individual or Legal Entity
      on behalf of whom a Contribution has been received by Licensor and
      subsequently incorporated within the Work.

   2. Grant of Copyright License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      copyright license to reproduce, prepare Derivative Works of,
      publicly display, publicly perform, sublicense, and distribute the
      Work and such Derivative Works in Source or Object form.

   3. Grant of Patent License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      (except as stated in this section) patent license to make, have made,
      use, offer to sell, sell, import, and otherwise transfer the Work,
      where such license applies only to those patent claims licensable
      by such Contributor that are necessarily infringed by their
      Contribution(s) alone or by combination of their Contribution(s)
      with the Work to which such Contribution(s) was submitted. If You
      institute patent litigation against any entity (including a
      cross-claim or counterclaim in a lawsuit) alleging that the Work
      or a Contribution incorporated within the Work constitutes direct
      or contributory patent infringement, then any patent licenses
      granted to You under this License for that Work shall terminate
      as of the date such litigation is filed.

   4. Redistribution. You may reproduce and distribute copies of the
      Work or Derivative Works thereof in any medium, with or without
      modifications, and in Source or Object form, provided that You
      meet the following conditions:

      (a) You must give any other recipients of the Work or
          Derivative Works a copy of this License; and

      (b) You must cause any modified files to carry prominent notices
          stating that You changed the files; and

      (c) You must retain, in the Source form of any Derivative Works
          that You distribute, all copyright, patent, trademark, and
          attribution notices from the Source form of the Work,
          excluding those notices that do not pertain to any part of
          the Derivative Works; and

      (d) If the Work includes a "NOTICE" text file as part of its
          distribution, then any Derivative Works that You distribute must
          include a readable copy of the NOTICE text file, including any
          acknowledgment of the original author and publisher.

      You may add Your own copyright statement to Your modifications and
      may provide additional or different license terms and conditions
      for use, reproduction, or distribution of Your modifications, or
      for any such Derivative Works as a whole, provided Your use,
      reproduction, or distribution of the Work otherwise complies with
      the conditions stated in this License.

   5. Submission of Contributions. Unless You explicitly state otherwise,
      any Contribution intentionally submitted for inclusion in the Work
      by You to the Licensor shall be intentionally submitted under the
      terms and conditions of this License, without any additional
      terms or conditions.

   6. Trademarks. This License does not grant permission to use the
      trade names, trademarks, service marks, or product names of the
      Licensor, except as required for reasonable and customary use in
      describing the origin of the Work and reproducing the content of
      the NOTICE file.

   7. Disclaimer of Warranty. Unless required by applicable law or
      agreed to in writing, Licensor provides the Work (and each
      Contributor provides its Contributions) on an "AS IS" BASIS,
      WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or
      implied.

   8. Limitation of Liability. In no event and under no legal theory,
      whether in tort (including negligence), contract, or otherwise,
      unless required by applicable law (such as deliberate and grossly
      negligent acts) or agreed to in writing, shall any Contributor be
      liable to You for damages, including any direct, indirect, special,
      incidental, or consequential damages of any character arising as a
      result of this License or out of the use or inability to use the
      Work.

   9. Accepting Warranty or Additional Liability. While redistributing
      the Work or Derivative Works thereof, You may choose to offer,
      and charge a fee for, acceptance of support, warranty, or indemnity
      agreement.
```

---

## 2. Clean-Room Acoustic & DSP Scientific References

All DSP algorithms in `asmr_companion/core/` (`binaural_dsp.py`, `room_acoustics.py`, `soundscape.py`) are clean-room pure-NumPy MIT implementations inspired by published acoustics literature:

- **Rigid-Sphere Near-Field Distance Variation Function (DVF)**: Kan, A., Jin, C., & van Schaik, A. (2009). *A psychophysical evaluation of near-field head-related transfer functions synthesized using a distance variation function*. J. Acoust. Soc. Am., 125(4), 2233–2242.
- **Spherical-Head Acoustic Diffraction & ITD**: Duda, R. O., & Martens, W. L. (1998). *Range dependence of the response of a spherical head model*. J. Acoust. Soc. Am., 104(5), 3048–3058.
- **Near-Field Auditory Localization**: Brungart, D. S., & Rabinowitz, W. M. (1999). *Auditory localization of nearby sources*. J. Acoust. Soc. Am., 106(3), 1465–1479.
- **Shoebox Image-Source Early Reflections**: Allen, J. B., & Berkley, D. A. (1979). *Image method for efficiently simulating small-room acoustics*. J. Acoust. Soc. Am., 65(4), 943–950.

---

## 3. Bundled CC0 1.0 Universal Audio Starter Pack (`asmr_companion/assets/cc0_starter/`)

All 21 audio stems in `asmr_companion/assets/cc0_starter/` are distributed under **CC0 1.0 Universal (Public Domain Dedication)** (see full per-file ledger in `asmr_companion/assets/CC0_AUDIO_ATTRIBUTION.md`), including:

- **USC School of Cinematic Arts / Craig Smith Archives (CC0-1.0)**: `rain_roof_cozy.ogg`, `fireplace_crackle.ogg`, `heartbeat_warm_slow.flac` (52.0 BPM), `wind_winter_blizzard.ogg`, `stream_gentle_flow.ogg`.
- **FreePats Project — Upright Piano KW (CC0-1.0)**: `piano_kawai_c4_soft.ogg`, `piano_kawai_a3_soft.ogg` (Gonzalo & Roberto).
- **Kenney.nl RPG Audio (CC0-1.0)**: `foley_book_page_flip.ogg`, `foley_book_page_turn_soft.ogg`, `fabric_cloth_rustle.ogg`, `fabric_blanket_soft.ogg` (Kenney Vleugels).
- **Freesound CC0-1.0 Curated Real Field & Binaural Recordings**:
  - `cc0_ear_cleaning_binaural_fluffy.ogg` — `CAT-FOX_ALEX` (Freesound `#887068`, *"ASMR Test 5"*, CC0-1.0)
  - `cc0_ear_cleaning_soft_bristle.ogg` — `Vrymaa` (Freesound `#753283`, *"Paintbrush Hairbrush - Soft brush"*, CC0-1.0)
  - `cc0_ear_brushing_binaural_warm.ogg` — `Elias79` (Freesound `#690077`, *"ASMR Rubbing ear.mp3"*, CC0-1.0)
  - `cc0_ear_brushing_palm_cupping.ogg` — `Seth_Makes_Sounds` (Freesound `#621311`, *"Rubbing The Wind Screen of My Microphone"*, CC0-1.0)
  - `cc0_ear_licking_binaural_crisp.ogg` — `owenfrteam` (Freesound `#801442`, *"ASMR licking"*, CC0-1.0)
  - `cc0_mouth_crisp_tingles_real.ogg` — `ASMR_Tingles` (Freesound `#530346`, *"ASMR Mouth Sounds 1.wav"*, CC0-1.0)
  - `cc0_heartbeat_deep_sleep_50bpm.ogg` — `SurpassGlass` (Freesound `#750177`, *"50_BPM"*, CC0-1.0)
  - `cc0_fabric_duvet_snuggle.ogg` — `OwlStorm` (Freesound `#320137`, *"Blanket Movement 1"*, CC0-1.0)
  - `cc0_fabric_pillow_duvet_stereo.ogg` — `Greaseball` (Freesound `#666584`, *"rustling duvet stereo.wav"*, CC0-1.0)
  - `cc0_foley_long_hair_brushing.ogg` — `simone_ds` (Freesound `#366067`, *"brushing hair.wav"*, CC0-1.0)

---

## 4. Bundled AI-Generated Tactile Pack (`asmr_companion/assets/tactile_starter/`)

All 13 tactile/ambient stems in `asmr_companion/assets/tactile_starter/` are cleanly separated from the `CC0-1.0` pack above and distributed under **`AI-Generated-Tactile-Pack`** (**Curated AI-Generated ASMR Tactile Audio — royalty-free commercial output**, synthesized via paid commercial ElevenLabs Sound Effects v2 API and mastered to 48 kHz Ogg Vorbis with zero human-voice contamination):

- `tactile_ear_cleaning_goose_feather.ogg` (`ear_cleaning`, `hrtf_mono`, 12.00 s)
- `tactile_ear_brushing_fingertip_lobe.ogg` (`ear_brushing`, `hrtf_mono`, 12.00 s)
- `tactile_ear_licking_velvet_moisture.ogg` (`ear_licking`, `hrtf_mono`, 10.00 s)
- `tactile_ear_licking_silky_glide.ogg` (`ear_licking`, `hrtf_mono`, 10.00 s)
- `tactile_mouth_soft_lip_tingles.ogg` (`mouth_sounds`, `hrtf_mono`, 10.00 s)
- `tactile_mouth_gentle_lip_pops.ogg` (`mouth_sounds`, `hrtf_mono`, 10.00 s)
- `tactile_breath_velvet_air_puff.ogg` (`breath`, `hrtf_mono`, 12.00 s)
- `tactile_breath_cozy_ear_breeze.ogg` (`breath`, `hrtf_mono`, 12.00 s)
- `tactile_fabric_silk_knit_pajama.ogg` (`fabric`, `hrtf_mono`, 12.00 s)
- `tactile_ambience_winter_snowfall_hush.ogg` (`ambience`, `stereo_bed`, 15.00 s)
- `tactile_ambience_warm_winter_room.ogg` (`ambience`, `stereo_bed`, 15.00 s)
- `tactile_foley_warm_teacup_pour.ogg` (`foley`, `hrtf_mono`, 10.00 s)
- `tactile_foley_fingertip_wood_silk.ogg` (`foley`, `hrtf_mono`, 12.00 s)
